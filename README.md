# AI Caregiving 服务端

AI Caregiving 为 ESP32 语音设备提供对话、设备管理与学习陪伴服务。当前发布对应语音服务 **R105**，与 [ESP-VoCat S31 固件 2.8.5](https://github.com/EthanMilk/AI-Caregiving-firmware) 配套。

设备在识别到有效提问的句尾后触发一次板端接话。接话、模型生成和 Vivi 语音预热可并行。正文遵循输入、输出云审，音频可播时接管板端播放。诊断分别记录接话、正文首帧和两者的衔接。

说「待机」「进入待机」「待机了」或「先待机」后，S31 播完提示并开始五分钟倒计时。待机期间用「小影」唤醒会取消倒计时，并复用仍可用的语音连接。

流式转写确认整句后可提前送审，只有与最终文本一致才复用审核结果。普通问答从句尾计时，首段审核预算为 4.5 秒，首帧下发预算为 5 秒。诊断记录输入审核、输出审核和首答准备的超时状态。

## 智控台截图

下图使用未绑定设备的演示角色，展示角色模板、提示词、语言及音色。

![智控台角色配置](docs/screenshots/role-configuration.png)

<details>
<summary>登录页与移动端角色配置</summary>

![智控台登录页](docs/screenshots/console-login.png)

![移动端角色配置](docs/screenshots/role-configuration-mobile.png)

</details>

## 项目结构

| 路径 | 用途 |
| --- | --- |
| `main/xiaozhi-server` | Python 语音会话、音频传输、ASR、LLM、TTS 与问答时序 |
| `main/manager-api` | Java 管理 API、设备绑定、角色配置、内容审核与数据库迁移 |
| `main/manager-web` | Web 智控台 |
| `main/manager-mobile` | 移动端 |
| `main/voiceprint-api` | 可选的声纹识别接口 |
| `main/digital-human` | 数字人界面与运行入口 |

## 从源码运行

准备 Python 3.10、Java 21、Maven、Node.js、MySQL 和 Redis。启动顺序为数据库和 Redis、管理 API、语音服务、智控台。

1. 在 MySQL 创建部署用数据库。按 `main/manager-api/src/main/resources/application-dev.yml` 的结构配置数据源和 Redis，然后启动管理 API。

   ~~~sh
   cd main/manager-api
   mvn -Dmaven.test.skip=true package
   java -jar target/xiaozhi-esp32-api.jar --server.port=8004
   ~~~

2. 从仓库根目录创建 Python 虚拟环境。在 `main/xiaozhi-server/data/.config.yaml` 写入当前部署的管理 API 地址与服务端密钥。基础字段参见 [config_from_api.yaml](main/xiaozhi-server/config_from_api.yaml)。在智控台配置 ASR、LLM、TTS 和输入、输出审核提供方。

   ~~~sh
   python -m venv .venv
   python -m pip install -r main/xiaozhi-server/requirements.txt
   python scripts/run-r104.py
   ~~~

   第二、三条命令使用已激活的虚拟环境。启动脚本运行当前检出的语音服务源码。语音服务常用端口为 WebSocket `8000` 和 HTTP `8003`，可由部署配置覆盖。设备接入所用的 TLS 证书、签名身份和 OTA 地址由各部署环境配置。

3. 启动智控台，把 `/xiaozhi/` API 请求指向管理 API。

   ~~~sh
   cd main/manager-web
   npm ci
   npm run serve
   ~~~

   正式静态文件由 `npm run build` 生成。完整部署结构参见 [全模块部署文档](docs/Deployment_all.md)。

4. 在智控台建好角色并绑定设备，在可信网络下核对唤醒与问答。设备运行诊断分别展示答案下发和板端首帧写入。确认本轮审核回执后，可用板端计时评估接话衔接。

启用 S31 专项路径时，在启动 Python 语音服务和 Java 管理 API 前，为两个进程设置相同的 `XIAOZHI_S31_DEVICE_MAC`，值为已绑定设备的实际 MAC。仓库使用示例设备标识。

发布树包含 R105 生效源码。部署密钥、运行数据库、设备注册资料、声纹模板和学习素材库由部署方单独管理。

## 上游与许可

服务端基于 [xinnan-tech/xiaozhi-esp32-server](https://github.com/xinnan-tech/xiaozhi-esp32-server)，声纹接口源自 [xinnan-tech/voiceprint-api](https://github.com/xinnan-tech/voiceprint-api)。许可证见 [LICENSE](LICENSE) 及各组件的许可文件。

