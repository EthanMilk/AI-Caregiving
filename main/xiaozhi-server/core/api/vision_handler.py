import json
import copy
from aiohttp import web
from config.logger import setup_logging
from core.api.base_handler import BaseHandler
from core.utils.util import get_vision_url, is_valid_image_file
from core.utils.vllm import create_instance
from config.config_loader import get_private_config_from_api
from core.utils.auth import AuthToken
import base64
import asyncio
import time
import io
import re
import uuid
import warnings
from PIL import Image
from core.handle.deviceVoiceHandle import camera_authorized, camera_diagnostic
from typing import Tuple, Optional
from plugins_func.register import Action

TAG = __name__

# 设置最大文件大小为5MB
MAX_FILE_SIZE = 5 * 1024 * 1024
MAX_QUESTION_SIZE = 4096
MAX_IMAGE_PIXELS = 16000000


class CameraAuthorizationError(PermissionError):
    def __init__(self, code='PERMISSION_DENIED'):
        super().__init__('Camera authorization was not confirmed')
        self.code = code


def valid_capture_image(data):
    """Decode bounded image bytes in memory; a magic header alone is not a frame."""
    if not isinstance(data, bytes) or not data or len(data) > MAX_FILE_SIZE or not is_valid_image_file(data):
        return False
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as image:
                if not (0 < image.width <= 8192 and 0 < image.height <= 8192
                        and image.width * image.height <= MAX_IMAGE_PIXELS):
                    return False
                image.verify()
            with Image.open(io.BytesIO(data)) as image:
                image.load()
        return True
    except Exception:
        return False


async def read_limited_part(field, limit):
    data = bytearray()
    while chunk := await field.read_chunk(8192):
        if len(data) + len(chunk) > limit:
            raise web.HTTPRequestEntityTooLarge(max_size=limit, actual_size=len(data) + len(chunk))
        data.extend(chunk)
    return data


async def read_vision_payload(request):
    reader = await request.multipart()
    question_field = await reader.next()
    if question_field is None:
        raise ValueError("缺少问题字段")
    question = (await read_limited_part(question_field, MAX_QUESTION_SIZE)).decode("utf-8")
    image_field = await reader.next()
    if image_field is None:
        raise ValueError("缺少图片文件")
    return question, await read_limited_part(image_field, MAX_FILE_SIZE)


class VisionHandler(BaseHandler):
    def __init__(self, config: dict, device_control=None):
        super().__init__(config)
        # 初始化认证工具
        self.auth = AuthToken(config["server"]["auth_key"])
        self.device_control = device_control
        self._vision_slots = asyncio.Semaphore(2)

    def _create_error_response(self, message: str, code='VISION_FAILED', request_id=None) -> dict:
        """创建统一的错误响应格式"""
        return {"success": False, "message": message, "code": code, "requestId": request_id}

    def _verify_auth_token(self, request) -> Tuple[bool, Optional[str]]:
        """验证认证token"""
        # 测试模式：允许特定测试令牌或跳过验证
        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            return False, None

        token = auth_header[7:]  # 移除"Bearer "前缀
        return self.auth.verify_token(token)

    async def handle_post(self, request):
        """处理 MCP Vision POST 请求"""
        response = None  # 初始化response变量
        owns_slot = False
        request_id = uuid.uuid4().hex
        protected_conn = permission = None
        try:
            # 验证token
            is_valid, token_device_id = self._verify_auth_token(request)
            if not is_valid:
                response = web.Response(
                    text=json.dumps(
                        self._create_error_response("无效的认证token或token已过期", 'PERMISSION_DENIED', request_id)
                    ),
                    content_type="application/json",
                    status=401,
                )
                return response

            # 获取请求头信息
            device_id = request.headers.get("Device-Id", "")
            client_id = request.headers.get("Client-Id", "")
            if device_id != token_device_id:
                raise CameraAuthorizationError()
            if self._vision_slots.locked():
                raise web.HTTPServiceUnavailable()
            await self._vision_slots.acquire()
            owns_slot = True
            current_config = copy.deepcopy(self.config)
            if current_config.get("read_config_from_api", False):
                current_config = await get_private_config_from_api(current_config, device_id, client_id)
            if current_config.get("monitor_protected"):
                protected_conn = await self._authorize_child_capture(device_id)
                permission = getattr(protected_conn, 'voice_camera_permission', None)
                supplied_id = permission.get('requestId') if isinstance(permission, dict) else None
                if isinstance(supplied_id, str) and re.fullmatch('[0-9a-f]{32}', supplied_id):
                    request_id = supplied_id

            question, image_data = await asyncio.wait_for(read_vision_payload(request), timeout=8)
            self.logger.bind(tag=TAG).debug(f"Vision question length: {len(question)}")
            if not valid_capture_image(image_data):
                camera_diagnostic('CAPTURE_FAILED', request_id, 'CAPTURE')
                response = web.json_response(self._create_error_response('没有收到可解码的有效画面，这次没有进行识别。', 'CAPTURE_FAILED', request_id), status=400)
                return response
            if protected_conn is not None:
                await self._recheck_child_capture(protected_conn, permission)

            # 将图片转换为base64编码
            image_base64 = base64.b64encode(image_data).decode("utf-8")

            select_vllm_module = current_config["selected_module"].get("VLLM")
            if not select_vllm_module:
                raise ValueError("您还未设置默认的视觉分析模块")

            vllm_type = (
                select_vllm_module
                if "type" not in current_config["VLLM"][select_vllm_module]
                else current_config["VLLM"][select_vllm_module]["type"]
            )

            if not vllm_type:
                raise ValueError(f"无法找到VLLM模块对应的供应器{vllm_type}")

            vllm = create_instance(
                vllm_type, current_config["VLLM"][select_vllm_module]
            )

            work = asyncio.create_task(asyncio.to_thread(vllm.response, question, image_base64))
            work.add_done_callback(self._release_vision_slot)
            owns_slot = False
            result = await asyncio.wait_for(asyncio.shield(work), timeout=25)
            if protected_conn is not None:
                await self._recheck_child_capture(protected_conn, permission)
                from core.handle.petHandle import text_allowed
                from core.utils.child_safety import review as review_content
                approval = await review_content(protected_conn, str(result)) if text_allowed(protected_conn, str(result)) else {'allowed': False}
                if approval.get('superseded') or approval.get('allowed') is not True:
                    camera_diagnostic('VISION_REJECTED', request_id, 'VISION')
                    response = web.json_response(self._create_error_response('画面识别结果未通过当前内容审核，可以换个安全的物品。', 'VISION_REJECTED', request_id))
                    return response
                await self._recheck_child_capture(protected_conn, permission)

            if not isinstance(result, str) or not result.strip():
                raise ValueError('EMPTY_VISION_RESULT')

            return_json = {
                "success": True,
                "action": Action.RESPONSE.name,
                "response": result,
                "requestId": request_id,
            }

            response = web.Response(
                text=json.dumps(return_json, separators=(",", ":")),
                content_type="application/json",
            )
        except web.HTTPRequestEntityTooLarge:
            response = web.json_response(self._create_error_response("图片或问题超过大小限制。", 'CAPTURE_FAILED', request_id), status=413)
        except web.HTTPServiceUnavailable:
            response = web.json_response(self._create_error_response("视觉服务繁忙，请稍后重试。", 'VISION_FAILED', request_id), status=503)
        except PermissionError as error:
            code = getattr(error, 'code', 'PERMISSION_DENIED')
            code = code if code in {'PERMISSION_DENIED','PERMISSION_UNVERIFIED'} else 'PERMISSION_DENIED'
            camera_diagnostic(code, request_id, 'AUTHORIZATION')
            response = web.json_response(self._create_error_response("本次拍照授权未获确认，请重新明确请求。", code, request_id), status=403)
        except asyncio.TimeoutError:
            camera_diagnostic('TIMEOUT', request_id, 'VISION')
            response = web.json_response(self._create_error_response('画面识别请求超时，请稍后再试。', 'TIMEOUT', request_id), status=504)
        except ValueError:
            camera_diagnostic('VISION_FAILED', request_id, 'VISION')
            return_json = self._create_error_response('这次画面识别请求没有完成，请检查配置和输入。', 'VISION_FAILED', request_id)
            response = web.Response(
                text=json.dumps(return_json, separators=(",", ":")),
                content_type="application/json",
            )
        except Exception:
            camera_diagnostic('VISION_FAILED', request_id, 'VISION')
            return_json = self._create_error_response("处理画面识别请求时发生错误。", 'VISION_FAILED', request_id)
            response = web.Response(
                text=json.dumps(return_json, separators=(",", ":")),
                content_type="application/json",
            )
        finally:
            if owns_slot:
                self._vision_slots.release()
            if response is not None:
                self._add_cors_headers(response)
        return response

    def _release_vision_slot(self, work):
        self._vision_slots.release()
        if not work.cancelled():
            work.exception()

    async def _authorize_child_capture(self, device_id):
        if self.device_control is None:
            raise CameraAuthorizationError('PERMISSION_UNVERIFIED')
        try:
            conn = self.device_control.connection(device_id)
        except web.HTTPException:
            raise CameraAuthorizationError('PERMISSION_UNVERIFIED')
        permission = getattr(conn, "voice_camera_permission", None)
        if not permission or permission.get("consumed") or permission.get("expires", 0) <= time.monotonic() or permission.get("generation") != conn.monitor_generation or conn.client_abort:
            raise CameraAuthorizationError()
        # Consume before awaiting a fresh policy check, so parallel uploads
        # cannot replay the same explicit camera request.
        permission["consumed"] = True
        if not await camera_authorized(conn, permission) or conn.client_abort or permission.get("generation") != conn.monitor_generation or getattr(conn,"voice_camera_permission",None) is not permission:
            raise CameraAuthorizationError(permission.get('_cameraAuthorizationReason', 'PERMISSION_UNVERIFIED'))
        return conn

    async def _recheck_child_capture(self, conn, permission):
        def current():
            stopped = getattr(conn, 'stop_event', None)
            return (isinstance(permission, dict) and getattr(conn, 'voice_camera_permission', None) is permission
                    and permission.get('consumed') is True and permission.get('expires', 0) > time.monotonic()
                    and permission.get('generation') == conn.monitor_generation and not conn.client_abort
                    and not (stopped is not None and stopped.is_set()))
        if not current():
            raise CameraAuthorizationError()
        if not await camera_authorized(conn, permission) or not current():
            raise CameraAuthorizationError(permission.get('_cameraAuthorizationReason', 'PERMISSION_UNVERIFIED'))

    async def handle_get(self, request):
        """处理 MCP Vision GET 请求"""
        try:
            vision_explain = get_vision_url(self.config)
            if vision_explain and len(vision_explain) > 0 and "null" != vision_explain:
                message = (
                    f"MCP Vision 接口运行正常，视觉解释接口地址是：{vision_explain}"
                )
            else:
                message = "MCP Vision 接口运行不正常，请打开data目录下的.config.yaml文件，找到【server.vision_explain】，设置好地址"

            response = web.Response(text=message, content_type="text/plain")
        except Exception as e:
            self.logger.bind(tag=TAG).error(f"MCP Vision GET请求异常: {e}")
            return_json = self._create_error_response("服务器内部错误")
            response = web.Response(
                text=json.dumps(return_json, separators=(",", ":")),
                content_type="application/json",
            )
        finally:
            self._add_cors_headers(response)
            return response
