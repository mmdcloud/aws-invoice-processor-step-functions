"""Unit tests for table_sanity_check Lambda handler."""

import unittest
from unittest.mock import MagicMock, patch
from botocore.exceptions import ClientError

import conftest  # Sets environment variables
import table_sanity_check


class TestTableSanityCheck(unittest.TestCase):
    """Test suite for table_sanity_check."""

    def setUp(self):
        self.valid_event = {
            "Records": [
                {
                    "s3": {
                        "bucket": {"name": "invoices-bucket"},
                        "object": {"key": "invoices/company%20invoice%2B1.pdf"},
                    }
                }
            ]
        }

    @patch.object(table_sanity_check, "textract")
    @patch.object(table_sanity_check, "s3")
    def test_happy_path_single_table(self, mock_s3, mock_textract):
        """Valid S3 object with 1 table passes sanity check with 200."""
        mock_s3.head_object.return_value = {
            "ContentLength": 10240,
            "ContentType": "application/pdf",
        }
        mock_textract.analyze_document.return_value = {
            "Blocks": [
                {
                    "Id": "table-1",
                    "BlockType": "TABLE",
                    "Confidence": 98.5,
                    "Relationships": [
                        {"Type": "CHILD", "Ids": ["cell-1", "cell-2"]}
                    ],
                },
                {
                    "Id": "cell-1",
                    "BlockType": "CELL",
                    "RowIndex": 1,
                    "ColumnIndex": 1,
                    "Confidence": 99.0,
                    "Relationships": [{"Type": "CHILD", "Ids": ["word-1"]}],
                },
                {"Id": "word-1", "BlockType": "WORD", "Text": "Description"},
                {
                    "Id": "cell-2",
                    "BlockType": "CELL",
                    "RowIndex": 1,
                    "ColumnIndex": 2,
                    "Confidence": 98.0,
                    "Relationships": [{"Type": "CHILD", "Ids": ["word-2"]}],
                },
                {"Id": "word-2", "BlockType": "WORD", "Text": "Amount"},
            ]
        }

        result = table_sanity_check.lambda_handler(self.valid_event, None)

        self.assertEqual(result["statusCode"], 200)
        body = result["body"]
        self.assertEqual(body["tables_count"], 1)
        self.assertEqual(body["total_header_fields"], 2)
        self.assertEqual(body["processing_status"], "SUCCESS")
        # Ensure S3 key was URL-unquoted
        mock_s3.head_object.assert_called_once_with(
            Bucket="invoices-bucket", Key="invoices/company invoice+1.pdf"
        )

    @patch.object(table_sanity_check, "textract")
    @patch.object(table_sanity_check, "s3")
    def test_zero_tables_detected(self, mock_s3, mock_textract):
        """Document with no tables reports tables_count 0 and NO_TABLES_FOUND."""
        mock_s3.head_object.return_value = {"ContentLength": 1024}
        mock_textract.analyze_document.return_value = {
            "Blocks": [
                {"Id": "p-1", "BlockType": "PAGE"}
            ]
        }

        result = table_sanity_check.lambda_handler(self.valid_event, None)

        self.assertEqual(result["statusCode"], 200)
        self.assertEqual(result["body"]["tables_count"], 0)
        self.assertEqual(result["body"]["processing_status"], "NO_TABLES_FOUND")

    @patch.object(table_sanity_check, "s3")
    def test_s3_object_not_found(self, mock_s3):
        """S3 NoSuchKey error returns 404 with error message."""
        error_response = {"Error": {"Code": "NoSuchKey", "Message": "The specified key does not exist."}}
        mock_s3.head_object.side_effect = ClientError(error_response, "HeadObject")

        result = table_sanity_check.lambda_handler(self.valid_event, None)

        self.assertEqual(result["statusCode"], 404)
        self.assertEqual(result["body"]["processing_status"], "S3_ACCESS_ERROR")

    @patch.object(table_sanity_check, "textract")
    @patch.object(table_sanity_check, "s3")
    def test_textract_client_error(self, mock_s3, mock_textract):
        """Textract UnsupportedDocumentException returns 422."""
        mock_s3.head_object.return_value = {"ContentLength": 500}
        error_response = {
            "Error": {
                "Code": "UnsupportedDocumentException",
                "Message": "Unsupported format",
            }
        }
        mock_textract.analyze_document.side_effect = ClientError(error_response, "AnalyzeDocument")

        result = table_sanity_check.lambda_handler(self.valid_event, None)

        self.assertEqual(result["statusCode"], 422)
        self.assertEqual(result["body"]["processing_status"], "TEXTRACT_ERROR")


if __name__ == "__main__":
    unittest.main()
