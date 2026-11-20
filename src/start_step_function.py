"""Lambda function that consumes S3 event notifications from an SQS queue

and starts AWS Step Functions execution for each invoice document.
Implements partial batch failure reporting (ReportBatchItemFailures)
and deterministic execution naming for distributed idempotency.
"""

import hashlib
import json
import logging
import os
import re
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
stepfunctions = boto3.client("stepfunctions", region_name=region)
step_function_arn = os.getenv("STEP_FUNCTION_ARN")


def generate_execution_name(s3_bucket: str, s3_key: str, message_id: str) -> str:
    """Generate an idempotent, valid AWS Step Functions execution name.
    
    Step Functions execution names must match [a-zA-Z0-9_-]+ and be <= 80 characters.
    """
    base_filename = os.path.basename(s3_key)
    sanitized_name = re.sub(r"[^a-zA-Z0-9_-]", "_", base_filename)[:30]
    seed = f"{s3_bucket}:{s3_key}:{message_id}"
    hash_digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]
    return f"inv_{sanitized_name}_{hash_digest}"[:80]


def lambda_handler(event, context):
    """Process a batch of SQS records and trigger Step Function executions."""
    logger.info("Received event with %d record(s)", len(event.get("Records", [])))
    execution_arns = []
    batch_item_failures = []

    if not step_function_arn:
        logger.error("STEP_FUNCTION_ARN environment variable is not configured.")
        # Mark all records as failed so they stay in SQS
        return {
            "statusCode": 500,
            "batchItemFailures": [
                {"itemIdentifier": r.get("messageId", "")}
                for r in event.get("Records", [])
                if r.get("messageId")
            ],
            "executionArns": [],
        }

    for record in event.get("Records", []):
        record_id = record.get("messageId")
        try:
            message_body = record.get("body", "")
            logger.info("Processing SQS message ID: %s", record_id)

            # Parse message payload
            body_json = json.loads(message_body) if isinstance(message_body, str) else message_body

            # Skip S3 test notifications (sent by AWS when bucket notifications are created)
            if body_json.get("Event") == "s3:TestEvent":
                logger.info("Skipping s3:TestEvent notification for message %s.", record_id)
                continue

            s3_records = body_json.get("Records")
            if not s3_records or not isinstance(s3_records, list):
                logger.warning("No S3 Records found in SQS message %s: %s", record_id, message_body)
                continue

            # Extract S3 metadata
            first_s3_record = s3_records[0].get("s3", {})
            s3_bucket = first_s3_record.get("bucket", {}).get("name", "unknown-bucket")
            s3_key = first_s3_record.get("object", {}).get("key", "unknown-key")

            # Generate deterministic execution name for idempotency
            execution_name = generate_execution_name(s3_bucket, s3_key, record_id)
            payload_input = message_body if isinstance(message_body, str) else json.dumps(message_body)

            try:
                response = stepfunctions.start_execution(
                    stateMachineArn=step_function_arn,
                    name=execution_name,
                    input=payload_input,
                )
                exec_arn = response.get("executionArn")
                execution_arns.append(exec_arn)
                logger.info("Started Step Function execution: %s (name: %s)", exec_arn, execution_name)

            except ClientError as ce:
                error_code = ce.response.get("Error", {}).get("Code", "")
                if error_code == "ExecutionAlreadyExists":
                    # Idempotent deduplication: execution already running or succeeded with identical input
                    logger.info("Execution %s already exists for S3 document s3://%s/%s; skipping duplicate.", execution_name, s3_bucket, s3_key)
                else:
                    raise

        except Exception as e:
            logger.exception("Failed processing SQS record %s: %s", record_id or "unknown", str(e))
            if record_id:
                batch_item_failures.append({"itemIdentifier": record_id})

    logger.info("Batch summary: %d execution(s) started, %d item failure(s)", len(execution_arns), len(batch_item_failures))
    return {
        "statusCode": 200,
        "batchItemFailures": batch_item_failures,
        "executionArns": execution_arns,
    }
