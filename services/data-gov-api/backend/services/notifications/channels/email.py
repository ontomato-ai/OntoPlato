"""邮件渠道适配器"""
import asyncio
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from typing import Dict, Any
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.database import AsyncSessionLocal
from app.models import User
from app.models.notification_models import NotificationChannelConfig
from app.log_config import get_logger
from app.config import settings
from .base import ChannelHandler

logger = get_logger(__name__)


class EmailHandler(ChannelHandler):
    """邮件渠道处理器"""

    async def send(
        self,
        user_id: int,
        title: str,
        content: str,
        context_data: Dict[str, Any] = None,
        **kwargs
    ) -> bool:
        """发送邮件"""
        try:
            # 获取邮件配置
            config = await self._get_config()
            if not config or not await self.validate_config(config):
                logger.warning("Email config not found")
                return False

            # 获取用户邮箱
            to_email = await self._get_user_email(user_id)
            if not to_email:
                logger.warning(f"No email for user {user_id}")
                return False

            # 格式化邮件
            msg = await self.format_message(title, content, config, to_email)

            # 发送邮件
            host = config.get('host')
            port = config.get('port', 465)
            username = config.get('username')
            password = config.get('password')

            def _send_message():
                if config.get('use_ssl', True):
                    with smtplib.SMTP_SSL(host, port, timeout=10) as server:
                        server.login(username, password)
                        server.sendmail(config.get('from', username), [to_email], msg.as_string())
                else:
                    with smtplib.SMTP(host, port, timeout=10) as server:
                        server.login(username, password)
                        server.sendmail(config.get('from', username), [to_email], msg.as_string())

            await asyncio.to_thread(_send_message)
            logger.info("Email notification sent for user_id=%s", user_id)
            return True

        except Exception as e:
            logger.error("Failed to send email for user_id=%s (%s)", user_id, type(e).__name__)
            return False

    async def _get_config(self) -> Dict[str, Any]:
        """获取邮件配置"""
        try:
            async with AsyncSessionLocal() as db:
                result = await db.execute(
                    select(NotificationChannelConfig).where(
                        NotificationChannelConfig.name == "email",
                        NotificationChannelConfig.is_enabled == True
                    )
                )
                config_record = result.scalar_one_or_none()
                if config_record:
                    return config_record.config
        except Exception as e:
            logger.warning(f"Failed to get email config: {e}")

        # 回退到配置文件
        return {
            'host': getattr(settings, 'EMAIL_HOST', None),
            'port': getattr(settings, 'EMAIL_PORT', 465),
            'username': getattr(settings, 'EMAIL_USERNAME', None),
            'password': getattr(settings, 'EMAIL_PASSWORD', None),
            'from': getattr(settings, 'EMAIL_FROM', None),
            'use_ssl': True
        }

    async def _get_user_email(self, user_id: int) -> str:
        """获取用户邮箱"""
        try:
            async with AsyncSessionLocal() as db:
                result = await db.execute(
                    select(User).where(User.id == user_id)
                )
                user = result.scalar_one_or_none()
                if user:
                    return user.email
        except Exception as e:
            logger.warning(f"Failed to get user email: {e}")

        return None

    async def format_message(
        self,
        title: str,
        content: str,
        config: Dict[str, Any],
        to_email: str
    ) -> MIMEMultipart:
        """格式化邮件消息"""
        msg = MIMEMultipart('alternative')
        msg['Subject'] = title
        msg['From'] = config.get('from', 'notification@datagov.com')
        msg['To'] = to_email

        # 纯文本版本
        text_content = f"""{title}

{content}

---
来自智能数据治理平台
{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
"""
        text_part = MIMEText(text_content, 'plain', 'utf-8')
        msg.attach(text_part)

        # HTML 版本
        content_html = content.replace("\n", "<br>")
        html_content = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <style>
        body {{ font-family: Arial, sans-serif; line-height: 1.6; color: #333; }}
        .container {{ max-width: 600px; margin: 0 auto; padding: 20px; }}
        .header {{ background: linear-gradient(135deg, #4F46E5, #4338CA); color: white; padding: 20px; border-radius: 8px 8px 0 0; }}
        .content {{ background: #f8fafc; padding: 20px; border: 1px solid #e2e8f0; border-top: none; border-radius: 0 0 8px 8px; }}
        .footer {{ margin-top: 20px; padding-top: 15px; border-top: 1px solid #e2e8f0; color: #64748b; font-size: 12px; }}
        .button {{ display: inline-block; background: #4F46E5; color: white; padding: 10px 20px; text-decoration: none; border-radius: 6px; margin-top: 15px; }}
    </style>
</head>
<body>
    <div class="container">
        <div class="header">
            <h2 style="margin: 0;">{title}</h2>
        </div>
        <div class="content">
            <p>{content_html}</p>
        </div>
        <div class="footer">
            <p>来自智能数据治理平台<br>
            {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</p>
        </div>
    </div>
</body>
</html>
"""
        html_part = MIMEText(html_content, 'html', 'utf-8')
        msg.attach(html_part)

        return msg

    async def validate_config(self, config: Dict[str, Any]) -> bool:
        """验证邮件配置"""
        required = ['host', 'port', 'username', 'password']
        return all(config.get(key) for key in required)
