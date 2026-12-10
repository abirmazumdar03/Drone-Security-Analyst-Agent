from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage

from .config import Settings
from .models import Alert

logger = logging.getLogger(__name__)


class NotificationService:
    """Optional SNS SMS and SMTP email adapter; dry-run is the safe default for sample footage."""

    def __init__(self, settings: Settings):
        self.settings = settings

    def send_alert(self, alert: Alert | dict) -> str:
        payload = alert.as_dict() if isinstance(alert, Alert) else alert
        message = f"[{payload['level']}] {payload['title']} at {payload['timestamp']} ({payload['zone']}). {payload['recommendation']}"
        if not self.settings.sns_topic_arn:
            return "not_configured"
        if self.settings.notification_dry_run:
            logger.info("SNS dry run: %s", message)
            return "dry_run"
        try:
            import boto3
            boto3.client("sns", region_name=self.settings.aws_region).publish(
                TopicArn=self.settings.sns_topic_arn, Message=message,
                Subject=f"Drone alert: {payload['title'][:90]}",
            )
            return "sent"
        except Exception as error:
            logger.exception("SNS notification failed (%s)", type(error).__name__)
            return "failed"

    def send_maintenance_email(self, subject: str, body: str) -> str:
        if not self.settings.notification_email or not self.settings.smtp_host:
            return "not_configured"
        if self.settings.notification_dry_run:
            logger.info("SMTP dry run to %s: %s", self.settings.notification_email, subject)
            return "dry_run"
        message = EmailMessage()
        message["Subject"] = subject
        message["From"] = self.settings.smtp_username or "drone-agent@localhost"
        message["To"] = self.settings.notification_email
        message.set_content(body)
        try:
            with smtplib.SMTP(self.settings.smtp_host, self.settings.smtp_port, timeout=15) as server:
                server.starttls()
                if self.settings.smtp_username:
                    server.login(self.settings.smtp_username, self.settings.smtp_password or "")
                server.send_message(message)
            return "sent"
        except Exception as error:
            logger.exception("Maintenance email failed (%s)", type(error).__name__)
            return "failed"

