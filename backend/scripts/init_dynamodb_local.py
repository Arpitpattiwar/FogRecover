import os
from time import sleep

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError, ConnectionClosedError, EndpointConnectionError


def main():
    endpoint = os.environ["DYNAMODB_LOCAL_ENDPOINT"]
    if endpoint != "http://dynamodb:8000":
        raise RuntimeError("The initializer is limited to the DynamoDB Local Compose service")
    table = os.environ["DYNAMODB_TABLE"]
    client = boto3.client(
        "dynamodb", endpoint_url=endpoint, region_name=os.environ["AWS_REGION"],
        aws_access_key_id="Local", aws_secret_access_key="Local",
        config=Config(connect_timeout=2, read_timeout=4, retries={"total_max_attempts": 1}),
    )
    for attempt in range(30):
        try:
            client.create_table(
                TableName=table, BillingMode="PAY_PER_REQUEST",
                AttributeDefinitions=[
                    {"AttributeName": "PK", "AttributeType": "S"},
                    {"AttributeName": "SK", "AttributeType": "S"},
                ],
                KeySchema=[
                    {"AttributeName": "PK", "KeyType": "HASH"},
                    {"AttributeName": "SK", "KeyType": "RANGE"},
                ],
            )
            break
        except (ConnectionClosedError, EndpointConnectionError):
            if attempt == 29:
                raise
            sleep(1)
        except ClientError as error:
            if error.response["Error"]["Code"] != "ResourceInUseException":
                raise
            break
    client.get_waiter("table_exists").wait(
        TableName=table, WaiterConfig={"Delay": 1, "MaxAttempts": 15},
    )
    print("DynamoDB Local table is ready.")


if __name__ == "__main__":
    main()
