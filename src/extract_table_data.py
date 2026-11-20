"""Lambda function that extracts and parses structured tabular invoice data

using AWS Textract and persists line items into Amazon DynamoDB with automated TTL.
"""

import datetime
import json
import logging
import os
import time
import urllib.parse
import uuid
import boto3
from botocore.exceptions import ClientError

# Configure structured enterprise logging
logger = logging.getLogger(__name__)
log_level = os.getenv("LOG_LEVEL", "INFO").upper()
logger.setLevel(getattr(logging, log_level, logging.INFO))
if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(
        logging.Formatter(
            json.dumps(
                {
                    "timestamp": "%(asctime)s",
                    "level": "%(levelname)s",
                    "logger": "%(name)s",
                    "message": "%(message)s",
                }
            )
        )
    )
    logger.addHandler(handler)

region = os.getenv("AWS_REGION", os.getenv("AWS_DEFAULT_REGION", "us-east-1"))
textract = boto3.client("textract", region_name=region)
s3 = boto3.client("s3", region_name=region)
dynamodb = boto3.resource("dynamodb", region_name=region)
table_name = os.getenv("DYNAMODB_TABLE", "invoice-records")


def extract_table_data(textract_response):
    """Extracts and formats structured table rows from Textract response blocks."""
    tables = []
    blocks = textract_response.get("Blocks", [])
    block_map = {b["Id"]: b for b in blocks}

    for block in blocks:
        if block.get("BlockType") == "TABLE":
            table_cells = []
            if "Relationships" in block:
                for rel in block["Relationships"]:
                    if rel.get("Type") == "CHILD":
                        for cell_id in rel.get("Ids", []):
                            cell_block = block_map.get(cell_id)
                            if cell_block and cell_block.get("BlockType") == "CELL":
                                table_cells.append(cell_block)

            # Group cells by row index
            rows_dict = {}
            for cell in table_cells:
                row_idx = cell.get("RowIndex", 1)
                rows_dict.setdefault(row_idx, []).append(cell)

            # Sort cells within each row by column index and collect text tokens
            table_rows = []
            for row_idx in sorted(rows_dict.keys()):
                cells_in_row = sorted(rows_dict[row_idx], key=lambda c: c.get("ColumnIndex", 0))
                row_texts = []
                for cell in cells_in_row:
                    cell_text_parts = []
                    if "Relationships" in cell:
                        for rel in cell["Relationships"]:
                            if rel.get("Type") == "CHILD":
                                for word_id in rel.get("Ids", []):
                                    word_block = block_map.get(word_id)
                                    if word_block and word_block.get("BlockType") == "WORD":
                                        cell_text_parts.append(word_block.get("Text", ""))
                    row_texts.append(" ".join(cell_text_parts).strip())
                table_rows.append(row_texts)

            tables.append(
                {
                    "table_id": block.get("Id"),
                    "confidence": str(round(block.get("Confidence", 0.0), 2)),
                    "rows": table_rows,
                }
            )

    return tables


def lambda_handler(event, context):
    """Extract tabular data from invoice document and store records in DynamoDB."""
    s3_bucket = None
    s3_key = None

    try:
        logger.info("Executing invoice table data extraction.")

        # Extract S3 records from either direct event or Step Functions wrapped payload
        records = event.get("Records")
        if not records and "Payload" in event and isinstance(event["Payload"], dict):
            records = event["Payload"].get("Records")

        if not records or not isinstance(records, list) or len(records) == 0:
            error_msg = f"No valid S3 Records found in event payload: {event}"
            logger.error(error_msg)
            return {
                "statusCode": 400,
                "state": "fail",
                "body": {"error": error_msg, "document": "unknown"},
            }

        # Safe URL decoding of bucket and object key
        raw_bucket = records[0].get("s3", {}).get("bucket", {}).get("name", "")
        raw_key = records[0].get("s3", {}).get("object", {}).get("key", "")
        s3_bucket = urllib.parse.unquote_plus(raw_bucket)
        s3_key = urllib.parse.unquote_plus(raw_key)

        logger.info("Processing invoice: s3://%s/%s", s3_bucket, s3_key)

        # Confirm object exists before calling Textract
        try:
            head_response = s3.head_object(Bucket=s3_bucket, Key=s3_key)
            logger.info("S3 Object verified. ContentLength: %d", head_response.get("ContentLength", 0))
        except ClientError as ce:
            error_code = ce.response.get("Error", {}).get("Code", "Unknown")
            logger.error("Failed to access object s3://%s/%s: %s", s3_bucket, s3_key, error_code)
            return {
                "statusCode": 404 if error_code == "NoSuchKey" else 403,
                "state": "fail",
                "body": {
                    "error": f"S3 access error: {error_code}",
                    "document": f"s3://{s3_bucket}/{s3_key}",
                },
            }

        # Call Textract to extract tables
        logger.info("Calling AWS Textract analyze_document for s3://%s/%s", s3_bucket, s3_key)
        try:
            response = textract.analyze_document(
                Document={
                    "S3Object": {
                        "Bucket": s3_bucket,
                        "Name": s3_key,
                    }
                },
                FeatureTypes=["TABLES"],
            )
        except ClientError as ce:
            error_code = ce.response.get("Error", {}).get("Code", "TextractError")
            logger.error("Textract analyze_document failed: %s (%s)", error_code, str(ce))
            return {
                "statusCode": 422,
                "state": "fail",
                "body": {
                    "error": f"Textract extraction error: {error_code}",
                    "document": f"s3://{s3_bucket}/{s3_key}",
                },
            }

        # Structure table data
        tables = extract_table_data(response)
        logger.info("Extracted %d table(s) from document.", len(tables))

        # Store extracted data in DynamoDB
        record_id = str(uuid.uuid4())
        ttl_timestamp = int(time.time()) + (30 * 24 * 60 * 60)  # 30 days retention
        processed_time = datetime.datetime.now(datetime.timezone.utc).isoformat()

        table = dynamodb.Table(table_name)
        item = {
            "RecordId": record_id,
            "filename": s3_key,
            "bucket": s3_bucket,
            "document": f"s3://{s3_bucket}/{s3_key}",
            "tables_count": len(tables),
            "tables": tables,
            "tables_json": json.dumps(tables),
            "TimeToExist": ttl_timestamp,
            "processed_at": processed_time,
            "status": "COMPLETED",
        }

        try:
            table.put_item(Item=item)
            logger.info("Successfully persisted record %s to DynamoDB table %s", record_id, table_name)
        except ClientError as ce:
            error_code = ce.response.get("Error", {}).get("Code", "DynamoDBError")
            logger.error("DynamoDB put_item failed for record %s: %s", record_id, str(ce))
            return {
                "statusCode": 500,
                "state": "fail",
                "body": {
                    "error": f"DynamoDB persistence error: {error_code}",
                    "document": f"s3://{s3_bucket}/{s3_key}",
                },
            }

        return {
            "statusCode": 200,
            "state": "success",
            "body": {
                "record_id": record_id,
                "document": f"s3://{s3_bucket}/{s3_key}",
                "tables_count": len(tables),
                "tables": tables,
                "dynamodb_table": table_name,
            },
        }

    except Exception as e:
        logger.exception("Unexpected error in extract_table_data: %s", str(e))
        return {
            "statusCode": 500,
            "state": "fail",
            "body": {
                "error": str(e),
                "document": f"s3://{s3_bucket}/{s3_key}" if s3_bucket and s3_key else "unknown",
            },
        }
