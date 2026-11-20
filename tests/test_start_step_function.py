"""Unit tests for start_step_function Lambda handler."""

import json
import unittest
from unittest.mock import MagicMock, patch
from botocore.exceptions import ClientError

import conftest  # Sets environment variables
import start_step_function


class TestStartStepFunction(unittest.TestCase):
    """Test suite for start_step_function."""

    def setUp(self):
        self.sample_s3_body = {
            "Records": [
                {
                    "eventVersion": "2.1",
                    "eventSource": "aws:s3",
                    "awsRegion": "us-east-1",
                    "eventTime": "2026-11-20T10:00:00.000Z",
                    "eventName": "ObjectCreated:Put",
                    "s3": {
                        "s3SchemaVersion": "1.0",
                        "bucket": {"name": "invoices-test-bucket"},
                        "object": {"key": "invoices/2026/invoice-001.pdf", "size": 1024},
                    },
                }
            ]
        }
        self.sample_sqs_event = {
            "Records": [
                {
                    "messageId": "msg-001-uuid",
                    "receiptHandle": "handle-001",
                    "body": json.dumps(self.sample_s3_body),
                    "attributes": {"ApproximateReceiveCount": "1"},
                    "messageAttributes": {},
                    "eventSource": "aws:sqs",
                    "awsRegion": "us-east-1",
                }
            ]
        }

    @patch.object(start_step_function, "stepfunctions")
    def test_happy_path_starts_execution(self, mock_sfn):
        """Valid SQS S3 event successfully starts Step Function execution."""
        mock_sfn.start_execution.return_value = {
            "executionArn": "arn:aws:states:us-east-1:123456789012:execution:InvoiceProcessingWorkflow:exec-123",
            "startDate": 1700000000.0,
        }

        result = start_step_function.lambda_handler(self.sample_sqs_event, None)

        self.assertEqual(result["statusCode"], 200)
        self.assertEqual(len(result["batchItemFailures"]), 0)
        self.assertEqual(len(result["executionArns"]), 1)
        mock_sfn.start_execution.assert_called_once()
        call_kwargs = mock_sfn.start_execution.call_args[1]
        self.assertTrue(call_kwargs["name"].startswith("inv_invoice-001_pdf_"))

    @patch.object(start_step_function, "stepfunctions")
    def test_idempotent_execution_already_exists(self, mock_sfn):
        """ExecutionAlreadyExists ClientError is treated as idempotent success without batch failure."""
        error_response = {
            "Error": {
                "Code": "ExecutionAlreadyExists",
                "Message": "Execution Already Exists",
            }
        }
        mock_sfn.start_execution.side_effect = ClientError(error_response, "StartExecution")

        result = start_step_function.lambda_handler(self.sample_sqs_event, None)

        self.assertEqual(result["statusCode"], 200)
        self.assertEqual(len(result["batchItemFailures"]), 0)

    @patch.object(start_step_function, "stepfunctions")
    def test_client_error_records_batch_failure(self, mock_sfn):
        """Unhandled AWS ClientError adds messageId to batchItemFailures."""
        error_response = {
            "Error": {
                "Code": "InternalServerError",
                "Message": "Internal service error",
            }
        }
        mock_sfn.start_execution.side_effect = ClientError(error_response, "StartExecution")

        result = start_step_function.lambda_handler(self.sample_sqs_event, None)

        self.assertEqual(result["statusCode"], 200)
        self.assertEqual(len(result["batchItemFailures"]), 1)
        self.assertEqual(result["batchItemFailures"][0]["itemIdentifier"], "msg-001-uuid")

    @patch.object(start_step_function, "stepfunctions")
    def test_skips_s3_test_event(self, mock_sfn):
        """s3:TestEvent notifications are skipped and not sent to Step Functions."""
        test_event_body = {"Event": "s3:TestEvent", "Bucket": "invoices-test-bucket"}
        sqs_event = {
            "Records": [
                {
                    "messageId": "msg-test-event",
                    "body": json.dumps(test_event_body),
                }
            ]
        }

        result = start_step_function.lambda_handler(sqs_event, None)

        self.assertEqual(result["statusCode"], 200)
        self.assertEqual(len(result["batchItemFailures"]), 0)
        mock_sfn.start_execution.assert_not_called()

    @patch.object(start_step_function, "stepfunctions")
    def test_corrupt_message_body_reports_failure(self, mock_sfn):
        """Malformed non-JSON message body adds record to batchItemFailures."""
        sqs_event = {
            "Records": [
                {
                    "messageId": "corrupt-msg-001",
                    "body": "{invalid_json::;;}",
                }
            ]
        }

        result = start_step_function.lambda_handler(sqs_event, None)

        self.assertEqual(result["statusCode"], 200)
        self.assertEqual(len(result["batchItemFailures"]), 1)
        self.assertEqual(result["batchItemFailures"][0]["itemIdentifier"], "corrupt-msg-001")


if __name__ == "__main__":
    unittest.main()
