"""养成/配队/手法顾问。

已实现两套，输出同一个 Advice（schema.py）：
- local.py：本地规则，不调用 AI；
- ai.py：OpenAI 兼容大模型，输出经过本地校验。
角色档案见 profile.py，关卡见 game/scenes.py。

下面是接入攻略 RAG 之后的 Agent 设想：

Agent 循环（手写 function-calling，同 pet-health-rag/agent.py 的思路），工具：
- get_inventory：账号角色、武器、圣遗物（models.Inventory）
- get_scene：目标关卡信息（深渊层的敌人、元素抗性、限时；剧诗的可用角色）
- search_guides：社区攻略 RAG，按账号已有角色过滤
- calc_damage：确定性伤害/圣遗物最优解（计划接 Genshin Optimizer 的计算核心或自写公式）
- plan_gacha：gacha.planner 的概率计算
- export_bettergi：把推荐手法写成 BetterGI 战斗策略

原则：数值交给确定性计算，LLM 负责选人、解释和引用攻略；所有建议带攻略出处和版本号。
"""
