import json
import logging
import os

import boto3
from botocore.exceptions import BotoCoreError, ClientError

logger = logging.getLogger(__name__)


def operator_event(record):
    stream_record = record["dynamodb"]
    audit_key = stream_record["Keys"]["SK"]["S"]
    if record["eventName"] != "INSERT" or not audit_key.startswith("AUDIT#"):
        return None

    audit = json.loads(stream_record["NewImage"]["payload"]["S"])
    count = audit["details"]["invalidated_count"] if audit["type"] in ("CANCEL", "DELAY") else 0
    if count <= 0:
        return None

    return {
        "alert_id": record["eventID"],
        "disruption": "Delay" if audit["type"] == "DELAY" else "Cancellation",
        "services": ", ".join(audit["service_ids"]),
        "reopened_bookings": count,
        "revision": audit["resulting_revision"],
    }


def handler(event, _context):
    failures = []
    client = boto3.client("events")
    for record in event["Records"]:
        sequence = record["dynamodb"]["SequenceNumber"]
        try:
            detail = operator_event(record)
            if detail is None:
                continue
            response = client.put_events(Entries=[{
                "EventBusName": os.environ["EVENT_BUS_NAME"],
                "Source": "fogrecover.simulation",
                "DetailType": "Bookings reopened",
                "Detail": json.dumps(detail),
            }])
            if response["FailedEntryCount"]:
                logger.warning("EventBridge rejected an operator alert (%s)", response["Entries"][0]["ErrorCode"])
                failures.append({"itemIdentifier": sequence})
        except (KeyError, ValueError, TypeError, BotoCoreError, ClientError) as error:
            logger.warning("Could not publish operator alert (%s)", type(error).__name__)
            failures.append({"itemIdentifier": sequence})
    return {"batchItemFailures": failures}
