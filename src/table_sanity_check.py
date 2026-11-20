"""Lambda function that validates invoice table structure using AWS Textract.

Checks object availability in S3, analyzes layout features,
and ensures tabular structure is suitable for downstream extraction.
"""

import json
import logging
import os
import urllib.parse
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


def extract_cell_text(cell_block, block_map):
    """Extract full cell text by traversing child relationship blocks."""
    text_parts = []
    if "Relationships" in cell_block:
        for relationship in cell_block["Relationships"]:
            if relationship.get("Type") == "CHILD":
                for child_id in relationship.get("Ids", []):
                    child_block = block_map.get(child_id)
                    if child_block and child_block.get("BlockType") == "WORD":
                        text_parts.append(child_block.get("Text", ""))
    return " ".join(text_parts).strip()


def lambda_handler(event, context):
    """Validate that the uploaded invoice document contains valid tabular structures."""
    s3_bucket = None
    s3_key = None

    try:
        logger.info("Executing table sanity check on event payload.")

        # Extract S3 records from either direct event or Step Functions wrapped payload
        records = event.get("Records")
        if not records and "Payload" in event and isinstance(event["Payload"], dict):
            records = event["Payload"].get("Records")

        if not records or not isinstance(records, list) or len(records) == 0:
            error_msg = f"No valid S3 Records found in event payload: {event}"
            logger.error(error_msg)
            return {
                "statusCode": 400,
                "body": {
                    "error": error_msg,
                    "tables_count": 0,
                    "processing_status": "INVALID_EVENT",
                },
            }

        # Safe URL decoding of bucket and object key
        raw_bucket = records[0].get("s3", {}).get("bucket", {}).get("name", "")
        raw_key = records[0].get("s3", {}).get("object", {}).get("key", "")
        s3_bucket = urllib.parse.unquote_plus(raw_bucket)
        s3_key = urllib.parse.unquote_plus(raw_key)

        logger.info("Inspecting S3 object: s3://%s/%s", s3_bucket, s3_key)

        # Verify object existence and metadata in S3
        try:
            head_response = s3.head_object(Bucket=s3_bucket, Key=s3_key)
            content_length = head_response.get("ContentLength", 0)
            logger.info("S3 Object verified. ContentLength: %d bytes, ContentType: %s", content_length, head_response.get("ContentType"))
        except ClientError as ce:
            error_code = ce.response.get("Error", {}).get("Code", "Unknown")
            logger.error("Failed to access object s3://%s/%s: %s (%s)", s3_bucket, s3_key, error_code, str(ce))
            return {
                "statusCode": 404 if error_code == "NoSuchKey" else 403,
                "body": {
                    "error": f"S3 object access error: {error_code}",
                    "tables_count": 0,
                    "processing_status": "S3_ACCESS_ERROR",
                    "document": f"s3://{s3_bucket}/{s3_key}",
                },
            }

        # Execute AWS Textract document analysis for TABLES feature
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
            logger.error("Textract analyze_document failed for s3://%s/%s: %s (%s)", s3_bucket, s3_key, error_code, str(ce))
            return {
                "statusCode": 422,
                "body": {
                    "error": f"Textract analysis error: {error_code}",
                    "tables_count": 0,
                    "processing_status": "TEXTRACT_ERROR",
                    "document": f"s3://{s3_bucket}/{s3_key}",
                },
            }

        tables_count = 0
        total_header_fields = 0
        table_details = []

        blocks = response.get("Blocks", [])
        block_map = {block["Id"]: block for block in blocks}

        # Traverse and evaluate all TABLE blocks
        for block in blocks:
            if block.get("BlockType") == "TABLE":
                tables_count += 1
                header_fields_count = 0
                table_info = {
                    "table_id": block.get("Id"),
                    "confidence": round(block.get("Confidence", 0.0), 2),
                    "header_fields": [],
                }

                # Evaluate table cell relationships
                if "Relationships" in block:
                    for relationship in block["Relationships"]:
                        if relationship.get("Type") == "CHILD":
                            for cell_id in relationship.get("Ids", []):
                                cell_block = block_map.get(cell_id)
                                if cell_block and cell_block.get("BlockType") == "CELL":
                                    if cell_block.get("RowIndex") == 1:
                                        header_fields_count += 1
                                        cell_text = extract_cell_text(cell_block, block_map)
                                        table_info["header_fields"].append(
                                            {
                                                "column_index": cell_block.get("ColumnIndex", 0),
                                                "text": cell_text,
                                                "confidence": round(cell_block.get("Confidence", 0.0), 2),
                                            }
                                        )

                table_info["header_fields_count"] = header_fields_count
                total_header_fields += header_fields_count
                table_details.append(table_info)

        result = {
            "tables_count": tables_count,
            "total_header_fields": total_header_fields,
            "table_details": table_details,
            "document": f"s3://{s3_bucket}/{s3_key}",
            "processing_status": "SUCCESS" if tables_count >= 1 else "NO_TABLES_FOUND",
        }

        logger.info("Sanity check completed successfully. Found %d table(s) in document.", tables_count)
        return {
            "statusCode": 200,
            "body": result,
        }

    except Exception as e:
        logger.exception("Unexpected error in table_sanity_check: %s", str(e))
        return {
            "statusCode": 500,
            "body": {
                "error": f"Unexpected error: {str(e)}",
                "tables_count": 0,
                "processing_status": "FAILED",
                "document": f"s3://{s3_bucket}/{s3_key}" if s3_bucket and s3_key else "unknown",
            },
        }
