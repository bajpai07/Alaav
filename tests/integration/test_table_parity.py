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
    """alaav-dev may hold seeded shelters/roles and real demo cases, but never anything a test created
    (test ids carry a per-run tag like T1a2b3c4d-)."""
    import re
    s = boto3.Session(profile_name=os.environ.get("AWS_PROFILE"), region_name=os.environ["AWS_REGION"])
    t = s.resource("dynamodb").Table("alaav-dev")
    items, kw = [], dict(ProjectionExpression="PK", ConsistentRead=True)
    while True:
        r = t.scan(**kw)
        items += r["Items"]
        if "LastEvaluatedKey" not in r:
            break
        kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]
    tagged = [i["PK"] for i in items if re.search(r"\bT[0-9a-f]{8}-|[#-]T[0-9a-f]{8}-", i["PK"])]
    assert tagged == [], f"test data leaked into alaav-dev: {tagged[:5]}"
    assert len(items) >= 14, "dev should hold the 12 seeded shelters + 2 role records"
