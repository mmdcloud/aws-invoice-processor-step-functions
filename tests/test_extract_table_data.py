"""Unit tests for extract_table_data Lambda handler."""

import unittest
from unittest.mock import MagicMock, patch
from botocore.exceptions import ClientError

import conftest  # Sets environment variables
import extract_table_data


class TestExtractTableData(unittest.TestCase):
    """Test suite for extract_table_data."""

    def setUp(self):
        self.valid_event = {
            "Records": [
                {
                    "s3": {
                        "bucket": {"name": "invoices-bucket"},
                        "object": {"key": "invoices/sample-invoice.pdf"},
                    }
                }
            ]
        }

    @patch.object(extract_table_data, "dynamodb")
    @patch.object(extract_table_data, "textract")
    @patch.object(extract_table_data, "s3")
    def test_happy_path_extracts_and_stores_in_dynamodb(self, mock_s3, mock_textract, mock_dynamodb):
        """Valid Textract response is parsed into table rows and saved to DynamoDB."""
        mock_s3.head_object.return_value = {"ContentLength": 2048}
        mock_textract.analyze_document.return_value = {
            "Blocks": [
                {
                    "Id": "table-block-1",
                    "BlockType": "TABLE",
                    "Confidence": 99.4,
                    "Relationships": [{"Type": "CHILD", "Ids": ["cell-1", "cell-2"]}],
                },
                {
                    "Id": "cell-1",
                    "BlockType": "CELL",
                    "RowIndex": 1,
                    "ColumnIndex": 1,
                    "Relationships": [{"Type": "CHILD", "Ids": ["word-1"]}],
                },
                {"Id": "word-1", "BlockType": "WORD", "Text": "Service"},
                {
                    "Id": "cell-2",
                    "BlockType": "CELL",
                    "RowIndex": 1,
                    "ColumnIndex": 2,
                    "Relationships": [{"Type": "CHILD", "Ids": ["word-2"]}],
                },
                {"Id": "word-2", "BlockType": "WORD", "Text": "Cost"},
            ]
        }

        mock_table = MagicMock()
        mock_dynamodb.Table.return_value = mock_table

        result = extract_table_data.lambda_handler(self.valid_event, None)

        self.assertEqual(result["statusCode"], 200)
        self.assertEqual(result["state"], "success")
        body = result["body"]
        self.assertEqual(body["tables_count"], 1)

        # Verify DynamoDB put_item call
        mock_table.put_item.assert_called_once()
        put_item = mock_table.put_item.call_args[1]["Item"]
        self.assertEqual(put_item["filename"], "invoices/sample-invoice.pdf")
        self.assertEqual(put_item["bucket"], "invoices-bucket")
        self.assertEqual(put_item["status"], "COMPLETED")
        self.assertIn("TimeToExist", put_item)
        self.assertGreater(put_item["TimeToExist"], 0)

    @patch.object(extract_table_data, "s3")
    def test_s3_error_returns_failure(self, mock_s3):
        """S3 error returns failure status."""
        error_response = {"Error": {"Code": "NoSuchKey", "Message": "Missing"}}
        mock_s3.head_object.side_effect = ClientError(error_response, "HeadObject")

        result = extract_table_data.lambda_handler(self.valid_event, None)

        self.assertEqual(result["statusCode"], 404)
        self.assertEqual(result["state"], "fail")

    @patch.object(extract_table_data, "dynamodb")
    @patch.object(extract_table_data, "textract")
    @patch.object(extract_table_data, "s3")
    def test_dynamodb_error_returns_500(self, mock_s3, mock_textract, mock_dynamodb):
        """DynamoDB put_item failure returns 500 status."""
        mock_s3.head_object.return_value = {"ContentLength": 2048}
        mock_textract.analyze_document.return_value = {"Blocks": []}
        mock_table = MagicMock()
        error_response = {"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "Throttled"}}
        mock_table.put_item.side_effect = ClientError(error_response, "PutItem")
        mock_dynamodb.Table.return_value = mock_table

        result = extract_table_data.lambda_handler(self.valid_event, None)

        self.assertEqual(result["statusCode"], 500)
        self.assertEqual(result["state"], "fail")


if __name__ == "__main__":
    unittest.main()
