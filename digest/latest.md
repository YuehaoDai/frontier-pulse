# Frontier Pulse 每日简报

ai · 2026-12-31 · 2026-12-31T07:59:10.460296Z

研判模式 llm_two_stage

初筛 0 条 · 注入拦截 0 条 · 低相关 0 条 · 规则降级 5 条

## 当日总评

本期收录 3 条更新。头条包括「阿里 ATH 发布 Qwen-Image-3.5：文生图、图生图与多轮连续编辑一体化」、「Unsloth 推出 Creative Studio：免费开源的本地图像、视频与音频生成工具」、「impeccable：向十余种编码 Agent 注入 polish/bolder/critique/audit 设计 skills 的技能包」。

## 1. 阿里 ATH 发布 Qwen-Image-3.5：文生图、图生图与多轮连续编辑一体化

阿里巴巴 ATH 发布 Qwen-Image-3.5，定位为图像生成与编辑一体模型，支持文生图、图生图和多轮连续编辑。官方材料称相较上一代生成更快、指令理解更准确，并更善于保留画面中无需改动的部分；但未给出模型规模、基准分数、速度数值、许可与访问方式，标题中的“百轮如初”也缺少可核验的多轮一致性指标。对电商、品牌广告和影视分镜团队，可优先在固定提示词与连续编辑任务上复现指令遵循、局部保持和单图成本，再决定是否接入生产。（65.70 分）

影响需要批量产出商品图、广告素材和分镜草图的内容团队：若多轮编辑能稳定保留主体与版式，可减少反复重绘和人工修图。接入前需验证连续编辑后的身份、文字和构图漂移，生成速度与调用成本，以及商用许可和内容安全策略。

[smol\_ai\_news](<https://qwen.ai/blog?id=qwen-image-3.5>) · [smol\_ai\_news](<https://latent.space/p/ainews-alibaba-ships-the-3-image-model-and-the-1-tts-model-qwen-image-3-5-and-qwen-audio-4-but-no-lo>)

## 2. Unsloth 推出 Creative Studio：免费开源的本地图像、视频与音频生成工具

Unsloth 发布 Unsloth Creative Studio，称可在个人电脑上生成图像、视频和音频，且免费、开源，并作为 Unsloth Desktop 的一部分提供。材料未给出支持模型清单、量化格式、内存或显存需求、生成分辨率与时长、速度基准和具体开源许可证，因此只能确认产品定位与本地运行方向，不能据此判断实际吞吐或质量。对隐私敏感或希望降低云调用成本的团队，可先在小规模素材上核验硬件兼容性、离线可用性和输出质量，再评估是否纳入工作流。（64.95 分）

影响希望把图像、视频和音频生成留在本地的内容团队与开发者：本地处理可能减少素材外传和云推理费用，但也会把硬件配置、模型管理和更新维护责任转移给使用者。选型前需确认目标机器能否满足显存和内存需求、支持哪些模型与输出规格，以及开源许可证对商用和再分发的要求。

演进脉络 · 2026-12-05 [Qwen4-35B-A3B 本地运行指南：覆盖 GGUF、内存/显存需求与 llama.cpp、MLX、Unsloth 基准](<https://unsloth.ai/docs/models/qwen4>) · 相较上次仅提供 Qwen4-35B-A3B 的本地运行指南，本次可核实的新增是推出免费开源的 Unsloth Creative Studio，把本地图像、视频与音频生成整合进 Unsloth Desktop；材料仍未给出硬件需求、模型清单或性能基准。

[smol\_ai\_news](<https://unsloth.ai/creative>) · [smol\_ai\_news](<https://latent.space/p/ainews-alibaba-ships-the-3-image-model-and-the-1-tts-model-qwen-image-3-5-and-qwen-audio-4-but-no-lo>)

## 3. impeccable：向十余种编码 Agent 注入 polish/bolder/critique/audit 设计 skills 的技能包

impeccable 是一套面向编码 Agent 的「设计词汇」技能包，通过一条安装命令把 polish、bolder、critique、audit 等设计类 skills 注入 Claude Code、Codex CLI、Gemini CLI 等十余种编码工具，目标是压制 AI 生成页面的模板化观感。材料未给出 skills 数量、版本号、许可证、安装命令写入的目录与所需权限，也没有生成效果的对照证据。有条件判断是：它属于提示层增强，不改变模型能力，效果高度依赖所用 Agent 与项目上下文。（46.50 分）

影响用编码 Agent 产出前端界面的开发者和需要统一 UI 风格的团队：价值在于把设计评审变成可复用的提示资产，但成本是安装脚本会写入多个工具的配置目录。上线前应核对发布者身份、固定版本、写入路径与是否联网，并在隔离环境中先审阅安装脚本。

[github\_trending](<https://github.com/pbakaus/impeccable>) · [github\_trending](<https://github.com/trending?since=daily>) · [skills\_sh\_leaderboard](<https://www.skills.sh/pbakaus/impeccable/adapt>) · [skills\_sh\_trending](<https://www.skills.sh/pbakaus/impeccable/impeccable>)
