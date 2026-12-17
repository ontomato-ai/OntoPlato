from typing import Dict, Any, List, Optional
from pydantic import BaseModel, Field

class MetaInfo(BaseModel):
    scope: str = Field(..., description="system or project")
    scope_id: Optional[int] = None
    updated_at: Optional[str] = None

class SystemSettingsSnapshotResponse(BaseModel):
    meta: MetaInfo
    sections: Dict[str, Any] = Field(..., description="各模块设置摘要")
    locks: List[str] = Field(default_factory=list, description="系统锁定的配置项列表")
    overrides: List[str] = Field(default_factory=list, description="（系统快照不适用，但保持统一格式）")
    effective_config_summary: Dict[str, Any] = Field(default_factory=dict, description="最终生效的系统基线")

class ProjectSettingsSnapshotResponse(BaseModel):
    meta: MetaInfo
    sections: Dict[str, Any] = Field(..., description="各模块设置摘要")
    locks: List[str] = Field(default_factory=list, description="系统锁定的配置项列表，项目内无法修改")
    overrides: List[str] = Field(default_factory=list, description="本项目已覆盖的配置项列表")
    effective_config_summary: Dict[str, Any] = Field(default_factory=dict, description="最终生效的配置（综合了继承和覆盖）")
