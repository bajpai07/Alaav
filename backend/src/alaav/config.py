"""Environment-based configuration. No secrets live here: PINs are hashed in DynamoDB, AWS creds come from the role."""
import os
from dataclasses import dataclass

from .errors import AlaavError


@dataclass(frozen=True)
class Config:
    table: str
    region: str
    hold_seconds: int = 90               # demo default; set HOLD_SECONDS=600 for a realistic hold
    expiry_lambda_arn: str = ""
    scheduler_role_arn: str = ""
    schedule_group: str = "default"
    allowed_origins: tuple = ()
    bedrock_model_id: str = "global.amazon.nova-2-lite-v1:0"

    @classmethod
    def from_env(cls):
        try:
            hold = int(os.environ.get("HOLD_SECONDS", "90"))
        except ValueError:
            raise AlaavError("INTERNAL", "HOLD_SECONDS must be an integer")
        if not 1 <= hold <= 3600:
            raise AlaavError("INTERNAL", "HOLD_SECONDS must be 1..3600")
        return cls(table=os.environ["TABLE_NAME"], region=os.environ["AWS_REGION"], hold_seconds=hold,
                   expiry_lambda_arn=os.environ.get("EXPIRY_LAMBDA_ARN", ""),
                   scheduler_role_arn=os.environ.get("SCHEDULER_ROLE_ARN", ""),
                   schedule_group=os.environ.get("SCHEDULE_GROUP", "default"),
                   allowed_origins=tuple(o for o in os.environ.get("ALLOWED_ORIGINS", "").split(",") if o),
                   bedrock_model_id=os.environ.get("BEDROCK_MODEL_ID", "global.amazon.nova-2-lite-v1:0"))
