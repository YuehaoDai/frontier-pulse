# Frontier Pulse 每日简报

ai · 2026-12-02 · 2026-12-02T07:10:01.667000Z

研判模式 jev_plus_llm

初筛 17 条 · 注入拦截 0 条 · 低相关 4 条 · 规则降级 0 条

## 当日总评

当日最值得关注的是一条安全研究进展：Anthropic 借助内部研究模型发现并协助修复了 EDK II 中潜伏 18 年的漏洞，暴露面覆盖大多数服务器固件，但材料未给出 CVE 编号、影响版本与修复时间线，需以原始披露为准。另两条为 skills.sh 累计安装榜的常规观测，find-skills 与 agent-browser 分别累加约 3.3 千与 2.9 千次安装，未见版本或能力层面的实质变化，只能作为生态取用热度的弱信号。整体看，当日没有可直接改变模型或 Agent 能力与成本边界的更新，重点在于把固件供应链风险纳入审计视野。

## 1. Anthropic 内部研究模型发现并协助修补 EDK II 中潜伏 18 年的服务器固件漏洞

Anthropic 称其使用一个内部研究模型，在支撑大多数服务器固件的开源项目 EDK II 中发现一处存在 18 年的漏洞，并协助完成修补；公开材料说明漏洞成因、可利用人群，以及修复为何可能需要数月才能到达已部署机器。材料未给出 CVE 编号、受影响版本范围、利用前提与补丁提交记录，也未说明该研究模型的具体能力配置，因此只能确认「发现并协助修补」这一事实层面。有条件判断：运行自研或白牌服务器、固件更新周期较长的团队，应把 EDK II 补丁状态与固件发布链路列为待核查项，而非假定修复会随上游提交自动生效。（69.30 分）

固件位于操作系统与安全产品之下，常规扫描与 EDR 难以覆盖，运维与硬件采购团队需要据此核查在用机型的 EDK II 基线版本、厂商固件发布节奏与更新签名流程；安全团队则应等待 CVE 与补丁细节公开后验证自身暴露面，在此之前不宜基于本文推断具体攻击条件。

[anthropic\_sitemap](<https://www.anthropic.com/research/server-firmware-vulnerability>)

## 2. agent-browser 在 skills.sh 累计安装榜排第 2（1,773,788 次安装）

skills.sh 排行榜显示，agent-browser 以累计 1,773,788 次安装位列第 2。名称指向 Agent 的浏览器操作能力，但材料未说明实现方式、所控制的浏览器环境、会话与凭据处理策略，也没有版本号和审计信息。有条件判断：浏览器类 Skill 天然具备较大权限面，采用前必须确认可访问的域名范围、会话隔离方式与凭据存放位置。（23.90 分）

对准备为 Agent 接入网页操作能力的团队，这条只反映取用广度；在缺少权限清单与审计证据的情况下，贸然接入可能把登录态与内网页面暴露给不受控的自动化流程，应先做小范围隔离验证。

演进脉络 · 2026-11-30 [agent-browser 在 skills.sh 累计安装榜排第 2（1,770,880 次安装）](<https://www.skills.sh/vercel-labs/agent-browser/agent-browser>) · 相较 2026-11-30 的里程碑，累计安装数从 1,770,880 增至 1,773,788，增加 2,908 次，仍为同一榜单计数累加，材料未显示版本、权限或实现层面的实质推进。

[skills\_sh\_leaderboard](<https://www.skills.sh/vercel-labs/agent-browser/agent-browser>) · [skills\_sh\_trending](<https://www.skills.sh/vercel-labs/agent-browser/agent-browser>)

## 3. find-skills 在 skills.sh 累计安装榜排第 1（4,602,399 次安装）

skills.sh 排行榜显示，find-skills 以累计 4,602,399 次安装位列第 1。该数字是单一注册表的累计安装计数，材料未给出统计时间窗、版本号、去重口径，也未提供发布者身份、所需权限与安全审计结论。有条件判断：可将其视为生态内被广泛取用的线索，但累计安装量既不等于质量也不等于安全性，选型前仍需核查发布者、代码内容与权限范围。（23.10 分）

对正在挑选 Skill 的开发者与负责供应链准入的团队而言，这条只提供热度参照，不能替代审计；实际决策需要补齐版本锁定、网络访问范围与敏感数据处理方式的证据后再引入。

演进脉络 · 2026-11-30 [find-skills 在 skills.sh 累计安装榜排第 1（4,599,094 次安装）](<https://www.skills.sh/vercel-labs/skills/find-skills>) · 相较 2026-11-30 的里程碑，累计安装数从 4,599,094 增至 4,602,399，增加 3,305 次，属同一榜单计数的继续累加，未出现可核实的版本或能力变化。

[skills\_sh\_leaderboard](<https://www.skills.sh/vercel-labs/skills/find-skills>) · [skills\_sh\_trending](<https://www.skills.sh/vercel-labs/skills/find-skills>)
