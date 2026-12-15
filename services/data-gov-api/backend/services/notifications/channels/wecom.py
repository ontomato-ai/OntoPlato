"""企业微信渠道适配器"""
import httpx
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


class WeComHandler(ChannelHandler):
    """企业微信渠道处理器"""

    def __init__(self):
        self.api_url = "https://qyapi.weixin.qq.com"
        self._config = None

    async def send(
        self,
        user_id: int,
        title: str,
        content: str,
        context_data: Dict[str, Any] = None,
        **kwargs
    ) -> bool:
        """发送企微消息"""
        try:
            # 获取企微配置
            config = await self._get_config()
            if not config:
                logger.warning("WeCom config not found")
                return False

            # 获取 Access Token
            token = await self._get_access_token(config)
            if not token:
                logger.error("Failed to get WeCom access token")
                return False

            # 获取用户企微账号
            user_wecom_id = await self._get_user_wecom_id(user_id)
            if not user_wecom_id:
                logger.warning(f"No WeCom ID for user {user_id}")
                return False

            # 格式化消息
            payload = await self.format_message(title, content, context_data)
            payload['touser'] = user_wecom_id

            # 发送消息
            url = f"{self.api_url}/cgi-bin/message/send?access_token={token}"

            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.post(url, json=payload)
                result = response.json()

                if result.get('errcode') == 0:
                    logger.info(f"WeCom notification sent to user {user_id}")
                    return True
                else:
                    logger.error(f"WeCom send failed: {result}")
                    # 如果是 token 过期，尝试刷新
                    if result.get('errcode') == 40014:
                        await self._refresh_access_token(config)
                    return False

        except Exception as e:
            logger.exception(f"Failed to send WeCom notification: {e}")
            return False

    async def _get_config(self) -> Dict[str, Any]:
        """获取企微配置"""
        if self._config:
            return self._config

        try:
            async with AsyncSessionLocal() as db:
                result = await db.execute(
                    select(NotificationChannelConfig).where(
                        NotificationChannelConfig.name == "wecom",
                        NotificationChannelConfig.is_enabled == True
                    )
                )
                config_record = result.scalar_one_or_none()
                if config_record:
                    self._config = config_record.config
                    return self._config
        except Exception as e:
            logger.warning(f"Failed to get WeCom config: {e}")

        return None

    async def _get_access_token(self, config: Dict[str, Any]) -> str:
        """获取 Access Token"""
        try:
            async with AsyncSessionLocal() as db:
                result = await db.execute(
                    select(NotificationChannelConfig).where(
                        NotificationChannelConfig.name == "wecom_access_token"
                    )
                )
                token_record = result.scalar_one_or_none()
                if token_record:
                    return token_record.config.get('access_token')
        except Exception as e:
            logger.warning(f"Failed to get access token: {e}")

        return None

    async def _refresh_access_token(self, config: Dict[str, Any]):
        """刷新 Access Token"""
        try:
            url = f"{self.api_url}/cgi-bin/gettoken"
            params = {
                "corpid": config.get('corp_id'),
                "corpsecret": config.get('secret')
            }

            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(url, params=params)
                result = response.json()

                if result.get('errcode') == 0:
                    access_token = result.get('access_token')
                    expires_in = result.get('expires_in', 7200)

                    # 保存到数据库
                    async with AsyncSessionLocal() as db:
                        result = await db.execute(
                            select(NotificationChannelConfig).where(
                                NotificationChannelConfig.name == "wecom_access_token"
                            )
                        )
                        token_record = result.scalar_one_or_none()
                        if token_record:
                            token_record.config = {
                                'access_token': access_token,
                                'expires_at': datetime.now().timestamp() + expires_in
                            }
                        else:
                            token_record = NotificationChannelConfig(
                                name="wecom_access_token",
                                type="wecom",
                                config={
                                    'access_token': access_token,
                                    'expires_at': datetime.now().timestamp() + expires_in
                                }
                            )
                            db.add(token_record)
                        await db.commit()

                    self._config = config
                    logger.info("WeCom access token refreshed")
                    return access_token

        except Exception as e:
            logger.exception(f"Failed to refresh access token: {e}")

        return None

    async def _get_user_wecom_id(self, user_id: int) -> str:
        """获取用户的企微账号"""
        try:
            async with AsyncSessionLocal() as db:
                result = await db.execute(
                    select(User).where(User.id == user_id)
                )
                user = result.scalar_one_or_none()
                if user:
                    # 优先使用 wecom_id 字段
                    return getattr(user, 'wecom_id', None) or getattr(user, 'email', None)
        except Exception as e:
            logger.warning(f"Failed to get user WeCom ID: {e}")

        return None

    async def format_message(self, title: str, content: str, context_data: Dict = None) -> dict:
        """格式化企微消息"""
        return {
            "msgtype": "text",
            "agentid": self._config.get('agent_id') if self._config else None,
            "text": {
                "content": f"{title}\n\n{content}"
            }
        }

    async def validate_config(self, config: Dict[str, Any]) -> bool:
        """验证企微配置"""
        required = ['corp_id', 'agent_id', 'secret']
        return all(key in config for key in required)
