"""攻略 RAG。

- corpus.py：语料和切块。结构化游戏数据（胡桃元数据的角色技能/固有天赋/命座、圣遗物套装、武器特效）
  由 tc rag build 自动生成；用户自己的攻略用 tc guides add 导入（.md / .txt，可带 front matter）。
- wiki.py：tc rag fetch，从开放许可的 wiki（目前只有原神 BWIKI，CC BY-NC-SA 4.0）的 api.php 导入角色攻略、武器、
  圣遗物套装和深渊/剧诗页。
- search.py：jieba + BM25 关键词检索；配置了向量模型（OpenAI 兼容 /embeddings）时加向量检索并用 RRF 融合；
  按角色、场景、版本过滤；按版本、问题意图加权，旧资料标注「可能过时」。索引存在 data/rag/。
- evaluate.py：tc rag eval，用 tests/rag_eval/questions.jsonl 算 Recall@k 和 MRR，对比加权参数。

使用方：tc rag search、tc ask（检索后让模型带 [n] 引用回答）、advisor/ai.py（配队时把相关片段编号放进 prompt）。

版权：各来源的许可证调研见 docs/RAG_SOURCES.md。只全文收录许可证允许的来源，每块带出处、作者、链接、
许可证，引用时一起显示；抓取结果只存本地，不提交。不抓米游社、NGA、B 站专栏等没有开放许可的平台。
"""
