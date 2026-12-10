"""Local L3 Tiered Notification Dispatcher (Feishu Webhook, SMTP Email, P1 Daily Digest, P2 Archive)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import smtplib
import time
import urllib.parse
import uuid
from datetime import datetime, timezone
from email.mime.text import MIMEText
from typing import Any

import httpx

from radar_agent.models.schemas import CanonicalEvent, DeliveryRecord

_SEVERITY_LABELS = {"P0": "紧急", "P1": "重要", "P2": "一般", "Noise": "低相关"}


class LocalL3Dispatcher:
    """Parity implementation of Go services/go-core/internal/l3/dispatcher.go."""

    def __init__(self) -> None:
        self.feishu_webhook_url = os.getenv("FEISHU_WEBHOOK_URL", "").strip()
        self.feishu_secret = os.getenv("FEISHU_WEBHOOK_SECRET", "").strip()
        self.generic_webhook_url = os.getenv("GENERIC_WEBHOOK_URL", "").strip()
        self.generic_webhook_secret = os.getenv("GENERIC_WEBHOOK_SECRET", "").strip()
        self.smtp_host = os.getenv("SMTP_HOST", "").strip()
        self.smtp_port = int(os.getenv("SMTP_PORT", "587") or "587")
        self.smtp_user = os.getenv("SMTP_USER", "").strip()
        self.smtp_pass = os.getenv("SMTP_PASS", "").strip()
        self.alert_email_to = os.getenv("ALERT_EMAIL_TO", "").strip()
        self.workbench_base_url = os.getenv("WEB_WORKBENCH_URL", "http://localhost:8080").rstrip("/")

    def configure(
        self,
        feishu_webhook_url: str | None = None,
        generic_webhook_url: str | None = None,
        smtp_host: str | None = None,
        smtp_port: int | None = None,
        smtp_user: str | None = None,
        smtp_pass: str | None = None,
        alert_email_to: str | None = None,
        feishu_secret: str | None = None,
        generic_webhook_secret: str | None = None,
    ) -> None:
        if feishu_webhook_url is not None:
            self.feishu_webhook_url = feishu_webhook_url.strip()
        if feishu_secret is not None:
            self.feishu_secret = feishu_secret.strip()
        if generic_webhook_url is not None:
            self.generic_webhook_url = generic_webhook_url.strip()
        if generic_webhook_secret is not None:
            self.generic_webhook_secret = generic_webhook_secret.strip()
        if smtp_host is not None:
            self.smtp_host = smtp_host.strip()
        if smtp_port is not None and int(smtp_port) > 0:
            self.smtp_port = int(smtp_port)
        if smtp_user is not None:
            self.smtp_user = smtp_user.strip()
        if smtp_pass is not None:
            self.smtp_pass = smtp_pass.strip()
        if alert_email_to is not None:
            self.alert_email_to = alert_email_to.strip()

    def _sign_feishu_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not self.feishu_secret:
            return payload
        ts = str(int(time.time()))
        string_to_sign = f"{ts}\n{self.feishu_secret}".encode("utf-8")
        digest = hmac.new(string_to_sign, b"", digestmod=hashlib.sha256).digest()
        signed = dict(payload)
        signed["timestamp"] = ts
        signed["sign"] = base64.b64encode(digest).decode("utf-8")
        return signed

    def _signed_generic_url(self) -> str:
        url = self.generic_webhook_url
        if not self.generic_webhook_secret or "dingtalk.com" not in url:
            return url
        ts = str(int(time.time() * 1000))
        secret_enc = self.generic_webhook_secret.encode("utf-8")
        string_to_sign = f"{ts}\n{self.generic_webhook_secret}".encode("utf-8")
        hmac_code = hmac.new(secret_enc, string_to_sign, digestmod=hashlib.sha256).digest()
        sign = urllib.parse.quote_plus(base64.b64encode(hmac_code))
        sep = "&" if "?" in url else "?"
        return f"{url}{sep}timestamp={ts}&sign={sign}"

    @staticmethod
    def _check_webhook_response(resp: httpx.Response) -> None:
        resp.raise_for_status()
        try:
            body = resp.json()
        except Exception:
            return
        if isinstance(body, dict):
            code = body.get("code")
            if code is not None and code != 0:
                raise RuntimeError(f"code={code}: {body.get('msg') or body}")
            errcode = body.get("errcode")
            if errcode is not None and errcode != 0:
                raise RuntimeError(f"errcode={errcode}: {body.get('errmsg') or body}")

    def _build_generic_webhook_payload(self, title: str, markdown_text: str, plain_text: str) -> dict[str, Any]:
        if "qyapi.weixin.qq.com" in self.generic_webhook_url:
            return {
                "msgtype": "markdown",
                "markdown": {"content": markdown_text[:3800]},
            }
        return {
            "msgtype": "markdown",
            "markdown": {"title": title, "text": markdown_text[:3800]},
            "text": plain_text[:1800],
        }

    def send_test_message(self) -> dict[str, Any]:
        """Sends a test notification to configured Feishu / generic webhook channels."""
        sent: list[str] = []
        errors: list[str] = []
        if self.feishu_webhook_url:
            try:
                card = {
                    "msg_type": "interactive",
                    "card": {
                        "header": {"title": {"tag": "plain_text", "content": "✅ AI 生态雷达通知连通性测试"}, "template": "green"},
                        "elements": [{"tag": "markdown", "content": f"飞书 Webhook 配置有效！工作台地址：{self.workbench_base_url}"}],
                    },
                }
                with httpx.Client(timeout=10.0) as client:
                    resp = client.post(self.feishu_webhook_url, json=self._sign_feishu_payload(card))
                    self._check_webhook_response(resp)
                sent.append("feishu")
            except Exception as exc:
                errors.append(f"飞书: {exc}")
        if self.generic_webhook_url:
            try:
                payload = self._build_generic_webhook_payload(
                    title="AI 生态雷达测试通知",
                    markdown_text=f"### ✅ AI 生态雷达通知连通性测试\n工作台地址：{self.workbench_base_url}",
                    plain_text=f"[AI 生态雷达] 通知连通性测试成功 ({self.workbench_base_url})",
                )
                with httpx.Client(timeout=10.0) as client:
                    resp = client.post(self._signed_generic_url(), json=payload)
                    self._check_webhook_response(resp)
                sent.append("generic_webhook")
            except Exception as exc:
                errors.append(f"通用 Webhook: {exc}")

        if not self.feishu_webhook_url and not self.generic_webhook_url:
            return {"ok": False, "message": "请先填写飞书或钉钉/企微 Webhook URL 并保存后再测试。"}
        if errors:
            return {"ok": False, "sent": sent, "message": "; ".join(errors)}
        return {"ok": True, "sent": sent, "message": f"测试消息已成功发送至: {', '.join(sent)}"}

    def send_briefing(self, title: str, markdown_body: str) -> dict[str, Any]:
        """Pushes a Daily/Weekly Markdown briefing to configured Feishu / DingTalk / WeCom webhooks."""
        if not markdown_body.strip():
            return {"ok": False, "mode": "skipped", "sent": [], "message": "简报内容为空"}
        if not self.feishu_webhook_url and not self.generic_webhook_url:
            return {
                "ok": True,
                "mode": "dry_run",
                "sent": [],
                "message": "未配置群机器人 Webhook，已生成 Markdown 简报（可直接在设置中心配置飞书/钉钉/企微 Webhook）。",
            }
        sent: list[str] = []
        errors: list[str] = []
        if self.feishu_webhook_url:
            try:
                card = {
                    "msg_type": "interactive",
                    "card": {
                        "header": {"title": {"tag": "plain_text", "content": title}, "template": "blue"},
                        "elements": [{"tag": "markdown", "content": markdown_body[:3800]}],
                    },
                }
                with httpx.Client(timeout=10.0) as client:
                    resp = client.post(self.feishu_webhook_url, json=self._sign_feishu_payload(card))
                    self._check_webhook_response(resp)
                sent.append("feishu")
            except Exception as exc:
                errors.append(f"飞书: {exc}")
        if self.generic_webhook_url:
            try:
                payload = self._build_generic_webhook_payload(
                    title=title,
                    markdown_text=markdown_body,
                    plain_text=f"{title}\n\n{markdown_body[:1600]}",
                )
                with httpx.Client(timeout=10.0) as client:
                    resp = client.post(self._signed_generic_url(), json=payload)
                    self._check_webhook_response(resp)
                sent.append("generic_webhook")
            except Exception as exc:
                errors.append(f"通用 Webhook: {exc}")
        if errors:
            return {"ok": False, "mode": "error", "sent": sent, "message": "; ".join(errors)}
        return {"ok": True, "mode": "live", "sent": sent, "message": f"已成功推送至: {', '.join(sent)}"}

    def build_feishu_card(self, event: CanonicalEvent) -> dict[str, Any]:
        detail_url = f"{self.workbench_base_url}/?event={event.id}"
        return {
            "msg_type": "interactive",
            "card": {
                "header": {
                    "title": {
                        "tag": "plain_text",
                        "content": f"[{_SEVERITY_LABELS[event.severity]}] {event.title}",
                    },
                    "template": "red" if event.severity == "P0" else "blue",
                },
                "elements": [
                    {
                        "tag": "markdown",
                        "content": (
                            f"**核心变更**：{event.summary}\n\n"
                            f"**开发侧影响与行动建议**：{event.rd_impact.summary}\n\n"
                            f"**产品与业务影响**：{event.pm_impact.summary}"
                        ),
                    },
                    {
                        "tag": "action",
                        "actions": [
                            {
                                "tag": "button",
                                "text": {"tag": "plain_text", "content": "查看动态和原文对比"},
                                "type": "primary",
                                "url": detail_url,
                            }
                        ],
                    },
                ],
            },
        }

    def route_event(self, event: CanonicalEvent, force_realtime: bool = False) -> DeliveryRecord:
        now = datetime.now(timezone.utc)
        if event.severity == "P0" or force_realtime:
            severity_label = _SEVERITY_LABELS[event.severity]
            channel = "feishu"
            errors: list[str] = []
            live_sent: list[str] = []

            card = self.build_feishu_card(event)
            if self.feishu_webhook_url:
                try:
                    with httpx.Client(timeout=10.0) as client:
                        resp = client.post(self.feishu_webhook_url, json=self._sign_feishu_payload(card))
                        self._check_webhook_response(resp)
                    live_sent.append("feishu_live")
                except Exception as exc:
                    errors.append(f"feishu: {exc}")
            if self.generic_webhook_url:
                try:
                    md_text = (
                        f"### [{severity_label}] {event.title}\n"
                        f"- **核心变更**：{event.summary}\n"
                        f"- **开发侧影响与行动建议**：{event.rd_impact.summary}\n"
                        f"- **产品与业务影响**：{event.pm_impact.summary}\n"
                        f"- [查看详情]({self.workbench_base_url}/?event={event.id})"
                    )
                    generic_payload = self._build_generic_webhook_payload(
                        title=f"[{severity_label}] {event.title}",
                        markdown_text=md_text,
                        plain_text=f"[{severity_label}] {event.title}：{event.summary}",
                    )
                    with httpx.Client(timeout=10.0) as client:
                        resp = client.post(self._signed_generic_url(), json=generic_payload)
                        self._check_webhook_response(resp)
                    live_sent.append("webhook_live")
                except Exception as exc:
                    errors.append(f"webhook: {exc}")
            if self.smtp_host and self.alert_email_to:
                try:
                    msg = MIMEText(
                        f"{event.summary}\n\n查看动态和原文对比：{self.workbench_base_url}/?event={event.id}",
                        "plain",
                        "utf-8",
                    )
                    msg["Subject"] = f"[{severity_label}] {event.title}"
                    msg["From"] = self.smtp_user or "radar@localhost"
                    msg["To"] = self.alert_email_to
                    with smtplib.SMTP(self.smtp_host, self.smtp_port, timeout=10) as smtp:
                        if self.smtp_user and self.smtp_pass:
                            smtp.starttls()
                            smtp.login(self.smtp_user, self.smtp_pass)
                        smtp.sendmail(msg["From"], [self.alert_email_to], msg.as_string())
                    live_sent.append("email_live")
                except Exception as exc:
                    errors.append(f"email: {exc}")

            if errors:
                return DeliveryRecord(
                    id=str(uuid.uuid4()),
                    event_id=event.id,
                    channel=channel,
                    status="FAILED",
                    response_body="; ".join(errors),
                    sent_at=now,
                )

            mode_note = ", ".join(live_sent) if live_sent else "dry-run(no webhook/smtp configured)"
            return DeliveryRecord(
                id=str(uuid.uuid4()),
                event_id=event.id,
                channel=channel,
                status="SENT",
                response_body=f"SENT_REALTIME_P0 ({mode_note}) | card={json.dumps(card, ensure_ascii=False)[:420]}",
                sent_at=now,
            )

        if event.severity == "P1":
            return DeliveryRecord(
                id=str(uuid.uuid4()),
                event_id=event.id,
                channel="daily_digest",
                status="PENDING",
                response_body="QUEUED_DAILY_DIGEST_P1",
                sent_at=now,
            )

        return DeliveryRecord(
            id=str(uuid.uuid4()),
            event_id=event.id,
            channel="archive",
            status="SENT",
            response_body="ARCHIVED_P2",
            sent_at=now,
        )

    def send_daily_digest(self, events: list[CanonicalEvent]) -> dict[str, Any]:
        if not events:
            return {"status": "SKIPPED_EMPTY", "count": 0, "digest_markdown": ""}

        lines = []
        for idx, ev in enumerate(events, start=1):
            lines.append(
                f"{idx}. **[{ev.vendor}] {ev.title}** — {ev.summary} "
                f"([查看动态]({self.workbench_base_url}/?event={ev.id}))"
            )
        body = "\n".join(lines)
        card = {
            "msg_type": "interactive",
            "card": {
                "header": {
                    "title": {"tag": "plain_text", "content": f"重要提醒简报（{len(events)} 条）"},
                    "template": "blue",
                },
                "elements": [{"tag": "markdown", "content": body}],
            },
        }
        if self.feishu_webhook_url:
            with httpx.Client(timeout=10.0) as client:
                resp = client.post(self.feishu_webhook_url, json=self._sign_feishu_payload(card))
                self._check_webhook_response(resp)
            mode = "live_feishu"
        else:
            mode = "dry_run"

        return {
            "status": f"SENT_DAILY_DIGEST_{len(events)}",
            "mode": mode,
            "count": len(events),
            "digest_markdown": body,
        }
