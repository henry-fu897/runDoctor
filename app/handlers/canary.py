"""Canary handler: proves that Lambda can write to S3 and DynamoDB."""
import os
import time

import boto3

s3 = boto3.client("s3")
table = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])


def handler(event, context):
    stamp = str(int(time.time()))
    s3.put_object(
        Bucket=os.environ["BUCKET_NAME"],
        Key=f"canary/{stamp}.txt",
        Body=b"ok",
    )
    table.put_item(Item={"pk": f"canary#{stamp}"})
    return {"ok": True, "stamp": stamp}