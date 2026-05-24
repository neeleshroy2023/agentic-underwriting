from __future__ import annotations

import os

import boto3
import pytest
from moto import mock_aws

TABLE = "uw-agent-state"


@pytest.fixture(autouse=True)
def aws_env(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("DDB_TABLE", TABLE)


@pytest.fixture
def ddb_table():
    with mock_aws():
        ddb = boto3.resource("dynamodb", region_name="us-east-1")
        ddb.create_table(
            TableName=TABLE,
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
            AttributeDefinitions=[
                {"AttributeName": "PK", "AttributeType": "S"},
                {"AttributeName": "SK", "AttributeType": "S"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        yield ddb.Table(TABLE)


@pytest.fixture
def saver(ddb_table):
    # Clear runtime cache so saver picks up moto resource
    from app import runtime
    runtime.get_saver.cache_clear()
    runtime.get_graph.cache_clear()
    from app.checkpoint import DynamoDBSaver
    return DynamoDBSaver(table_name=TABLE)
