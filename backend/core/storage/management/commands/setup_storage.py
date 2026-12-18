"""Create the media bucket and make product images publicly readable. Idempotent; runs on
api start in development. Production buckets are provisioned by infrastructure instead."""

import json

from django.conf import settings
from django.core.management.base import BaseCommand

from core.storage import S3Storage


class Command(BaseCommand):
    help = "Create the S3 bucket and its public-read policy for product images."

    def handle(self, *args: object, **options: object) -> None:
        from botocore.exceptions import ClientError

        s3 = S3Storage()
        bucket = settings.S3["bucket"]
        try:
            s3.client.head_bucket(Bucket=bucket)
        except ClientError:
            s3.client.create_bucket(Bucket=bucket)
            self.stdout.write(f"created bucket {bucket}")
        # Only resized product images are public; originals, imports and exports stay private.
        policy = {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Allow",
                    "Principal": {"AWS": ["*"]},
                    "Action": ["s3:GetObject"],
                    "Resource": [f"arn:aws:s3:::{bucket}/tenants/*/products/*/w*.webp"],
                }
            ],
        }
        s3.client.put_bucket_policy(Bucket=bucket, Policy=json.dumps(policy))
        self.stdout.write("storage ready")
