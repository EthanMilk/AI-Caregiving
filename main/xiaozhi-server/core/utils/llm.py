import os
import sys

# 添加项目根目录到Python路径
current_dir = os.path.dirname(os.path.abspath(__file__))
project_root = os.path.abspath(os.path.join(current_dir, "..", ".."))
sys.path.insert(0, project_root)

from config.logger import setup_logging
import importlib
import hashlib
import json
import threading
from collections import OrderedDict

logger = setup_logging()
_http_providers = OrderedDict()
_http_providers_lock = threading.Lock()


def _new_provider(module, config, *args, **kwargs):
    provider = module.LLMProvider(*args, **kwargs)
    backup = config.get("fallback_provider")
    if module.__name__.endswith(".openai") and isinstance(backup, dict):
        if backup.get("type", "openai") != "openai" or backup.get("fallback_provider"):
            raise ValueError("Fallback must be a single OpenAI-compatible provider")
        from core.providers.llm.failover import FailoverLLM
        provider = FailoverLLM(provider, module.LLMProvider(backup),
                               config.get("fallback_cooldown", 90))
    elif module.__name__.endswith(".openai") and config.get('rate_limit_cooldown'):
        from core.providers.llm.failover import FailoverLLM
        provider = FailoverLLM(provider, cooldown=config['rate_limit_cooldown'])
    return provider


def create_instance(class_name, *args, **kwargs):
    # 创建LLM实例
    if os.path.isfile(os.path.join(project_root, 'core', 'providers', 'llm', class_name, f'{class_name}.py')):
        lib_name = f'core.providers.llm.{class_name}.{class_name}'
        # Concurrent wakes can find a module in sys.modules before the
        # importing thread has defined LLMProvider. Let importlib wait for it.
        module = importlib.import_module(lib_name)
        config = args[0] if args and isinstance(args[0], dict) else {}
        if class_name == "openai" and config.get("reuse_http_session") is True:
            # This provider stores HTTP transports and per-session stream IDs,
            # never dialogue history. Identical credentials/settings can reuse
            # TLS across wakes without sharing conversation or cancellation.
            key = hashlib.sha256(json.dumps(config, sort_keys=True, default=str).encode()).digest()
            with _http_providers_lock:
                if key in _http_providers:
                    provider = _http_providers.pop(key)
                    _http_providers[key] = provider
                    provider.prewarm_http()
                    return provider
                provider = _new_provider(module, config, *args, **kwargs)
                _http_providers[key] = provider
                while len(_http_providers) > 16:
                    _http_providers.popitem(last=False)
                return provider
        return _new_provider(module, config, *args, **kwargs)

    raise ValueError(f"不支持的LLM类型: {class_name}，请检查该配置的type是否设置正确")
