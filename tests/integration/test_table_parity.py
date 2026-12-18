"""The test table must have exactly the schema of the real table, or tests prove nothing."""
import os

import boto3


def _shape(d):
    t = d["Table"]
    return {
        "keys": sorted((k["AttributeName"], k["KeyType"]) for k in t["KeySchema"]),
        "attrs": sorted((a["AttributeName"], a["AttributeType"]) for a in t["AttributeDefinitions"]),
        "billing": t.get("BillingModeSummary", {}).get("BillingMode"),
        "gsis": sorted((g["IndexName"], tuple((k["AttributeName"], k["KeyType"]) for k in g["KeySchema"]),
                        g["Projection"]["ProjectionType"]) for g in t.get("GlobalSecondaryIndexes", [])),
    }


def test_test_table_schema_equals_dev_table_schema():
    s = boto3.Session(profile_name=os.environ.get("AWS_PROFILE"), region_name=os.environ["AWS_REGION"])
    c = s.client("dynamodb")
    dev, test = c.describe_table(TableName="alaav-dev"), c.describe_table(TableName="alaav-test")
    assert _shape(dev) == _shape(test)
    ttl = {n: c.describe_time_to_live(TableName=n)["TimeToLiveDescription"] for n in ("alaav-dev", "alaav-test")}
    assert ttl["alaav-dev"]["AttributeName"] == ttl["alaav-test"]["AttributeName"] == "ttl"
    assert ttl["alaav-dev"]["TimeToLiveStatus"] in ("ENABLED", "ENABLING")
    assert ttl["alaav-test"]["TimeToLiveStatus"] in ("ENABLED", "ENABLING")


def test_dev_table_holds_no_test_data():
    s = boto3.Session(profile_name=os.environ.get("AWS_PROFILE"), region_name=os.environ["AWS_REGION"])
    t = s.resource("dynamodb").Table("alaav-dev")
    r = t.scan(Select="COUNT", ConsistentRead=True)
    assert r["Count"] == 0, "alaav-dev must stay empty until real seed data is loaded deliberately"
