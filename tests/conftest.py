"""Shared test fixtures, mocks, and environment configuration."""

import os
import sys

# Add src to Python path for testing
src_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if src_path not in sys.path:
    sys.path.insert(0, src_path)

# Set mock AWS credentials for testing
os.environ["AWS_DEFAULT_REGION"] = "us-east-1"
os.environ["AWS_REGION"] = "us-east-1"
os.environ["AWS_ACCESS_KEY_ID"] = "testing-mock-key"
os.environ["AWS_SECRET_ACCESS_KEY"] = "testing-mock-secret"
os.environ["AWS_SECURITY_TOKEN"] = "testing-mock-token"
os.environ["AWS_SESSION_TOKEN"] = "testing-mock-session"
os.environ["STEP_FUNCTION_ARN"] = "arn:aws:states:us-east-1:123456789012:stateMachine:InvoiceProcessingWorkflow"
os.environ["DYNAMODB_TABLE"] = "invoice-records"
os.environ["LOG_LEVEL"] = "WARNING"
