"""数据接入配置加载器。"""
from typing import Any, Dict


class DataAccessConfig:
    """数据接入配置。"""
    
    def __init__(self, config: Dict[str, Any] | None = None):
        self._config = config or self._get_default_config()
    
    def _get_default_config(self) -> Dict[str, Any]:
        """获取默认配置。"""
        return {
            "quality_gates": {
                "format_diagnosis": {"min_confidence": 0.95},
                "semantic_inference": {"min_coverage": 1.0},
            },
            "human_gate": {
                "confirmation_timeout_hours": 24,
            },
            "llm": {
                "default_model": "configured-model",
                "temperature": 0.1,
                "max_tokens": 4000,
            },
            "harness": {
                "max_iterations": 3,
            },
            "timeouts": {
                "create_task_record": 30,
                "update_task_stage": 30,
                "update_task_status": 30,
                "run_analysis_graph": 3600,
                "finalize_data_access": 300,
            },
            "retry": {
                "max_attempts": 3,
                "initial_interval_seconds": 5,
                "maximum_interval_seconds": 60,
            },
        }
    
    def get_quality_gate_threshold(self, gate_name: str, threshold_name: str) -> float:
        """获取 Quality Gate 阈值。
        
        Args:
            gate_name: Gate 名称（如 format_diagnosis）
            threshold_name: 阈值名称（如 min_confidence）
        
        Returns:
            阈值
        """
        return self._config.get("quality_gates", {}).get(gate_name, {}).get(threshold_name, 0.0)
    
    def get_human_gate_timeout_hours(self) -> int:
        """获取 Human Gate 超时时间（小时）。"""
        return self._config.get("human_gate", {}).get("confirmation_timeout_hours", 24)
    
    def get_llm_model(self) -> str:
        """获取默认 LLM 模型。"""
        return self._config.get("llm", {}).get("default_model", "configured-model")
    
    def get_llm_temperature(self) -> float:
        """获取 LLM 温度。"""
        return self._config.get("llm", {}).get("temperature", 0.1)
    
    def get_llm_max_tokens(self) -> int:
        """获取 LLM 最大 tokens。"""
        return self._config.get("llm", {}).get("max_tokens", 4000)
    
    def get_max_iterations(self) -> int:
        """获取 AI Runtime 分析任务的历史兼容迭代上限。"""
        return self._config.get("harness", {}).get("max_iterations", 3)
    
    def get_activity_timeout(self, activity_name: str) -> int:
        """获取 Activity 超时时间（秒）。
        
        Args:
            activity_name: Activity 名称
        
        Returns:
            超时时间（秒）
        """
        return self._config.get("timeouts", {}).get(activity_name, 30)
    
    def get_retry_max_attempts(self) -> int:
        """获取重试最大次数。"""
        return self._config.get("retry", {}).get("max_attempts", 3)
    
    def get_retry_initial_interval(self) -> int:
        """获取重试初始间隔（秒）。"""
        return self._config.get("retry", {}).get("initial_interval_seconds", 5)
    
    def get_retry_maximum_interval(self) -> int:
        """获取重试最大间隔（秒）。"""
        return self._config.get("retry", {}).get("maximum_interval_seconds", 60)


# 全局配置实例
data_access_config = DataAccessConfig()
