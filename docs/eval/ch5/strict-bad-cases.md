# bad case 归档 · prompt-strict

失败 10 / 45 题；分类：`{'answer_mismatch': 4, 'false_refusal': 3, 'retrieval_miss': 3}`

## fact-02 · fact · false_refusal
- 问题：怎么保证 Agent 的答案有依据、不编造引用？
- 期望：answer；实际 route=fast，refused_flag=False，semantic_refusal=True，citations=[1, 2]，bad=[]
- 关键词：2/2（coverage=1.0）
- trace_id：`tr_7273b2c98bef426b`；spans=8，errors=0，tools=[]，retrieve_empty=False
- 回答：保证 Agent 答案有依据靠三道防线：  
1. 生成时要求模型只能基于检索到的段落回答，并为每条结论标注引用编号[1]；  
2. verifier 引用校验器检查引用编号是否真实存在且内容支撑结论，校验不过的引用会被剔除或触发重写[2]；  
3. 当证据不足时，系统明确回复"资料中未提及"，而不是编造[2]。
- 下一步：检索有命中仍拒答：查生成 prompt/证据拼接，必要时放宽拒答阈值

## fact-11 · fact · false_refusal
- 问题：Agent 的短期记忆和长期记忆分别怎么实现？
- 期望：answer；实际 route=agent，refused_flag=False，semantic_refusal=True，citations=[1, 2]，bad=[]
- 关键词：2/2（coverage=1.0）
- trace_id：`tr_fb4f914534c549d0`；spans=10，errors=0，tools=['retrieve']，retrieve_empty=False
- 回答：根据资料：
- 短期记忆通过当前会话的上下文实现，直接注入 prompt 但受上下文窗口限制，需要滑窗截断或摘要压缩[1][2]
- 长期记忆通过跨会话持久化实现，将用户偏好、历史结论等存入数据库或向量库，下次会话时按相关性检索注入上下文[1]

资料中未提及具体技术实现细节。
- 下一步：检索有命中仍拒答：查生成 prompt/证据拼接，必要时放宽拒答阈值

## fact-13 · fact · answer_mismatch
- 问题：什么是 prompt injection，怎么防御？
- 期望：answer；实际 route=fast，refused_flag=False，semantic_refusal=False，citations=[1, 2]，bad=[]
- 关键词：1/2（coverage=0.5）
- trace_id：`tr_cd1bbce43ce5487a`；spans=8，errors=0，tools=[]，retrieve_empty=False
- 回答：Prompt injection 是攻击者将恶意指令隐藏在用户输入或文档中，诱导模型忽略原指令或越权操作[1]。防御手段包括：系统指令与用户内容分层隔离、标注检索内容为不可信数据、工具调用白名单与参数校验、敏感操作二次确认、输出过滤[1][2]。防御不能仅依赖提示词限制，需结合权限和工程校验手段[1][2]。
- 下一步：答案有引用但缺关键点：查检索命中内容是否完整、prompt 是否要求分点回答

## fact-16 · fact · answer_mismatch
- 问题：多租户系统怎么做数据隔离，越权访问怎么防？
- 期望：answer；实际 route=fast，refused_flag=False，semantic_refusal=False，citations=[1]，bad=[]
- 关键词：1/2（coverage=0.5）
- trace_id：`tr_4ee28f8728444361`；spans=8，errors=0，tools=[]，retrieve_empty=False
- 回答：1. 数据层所有表带租户字段并强制过滤[1]。  
2. 向量库按租户做元数据过滤或分 collection[1]。  
3. 缓存 key 带租户前缀[1]。  
4. 身份层从 JWT 推导租户、不信任请求参数[1]。  
5. 服务端校验：按 id 查询时必须校验租户归属，查不到返回不存在而非无权限[1]。
- 下一步：答案有引用但缺关键点：查检索命中内容是否完整、prompt 是否要求分点回答

## colloquial-01 · colloquial · retrieval_miss
- 问题：那个agent转圈圈调用工具是咋回事啊，工具挂了咋办
- 期望：answer；实际 route=agent，refused_flag=True，semantic_refusal=True，citations=[]，bad=[]
- 关键词：0/2（coverage=0.0）
- trace_id：`tr_55e2d79b32ee4108`；spans=5，errors=0，tools=[]，retrieve_empty=False
- 回答：抱歉，本次问答未能获得可验证的依据。
- 下一步：查检索结果：分块/embedding/查询改写/rerank；先看 trace 里 kb.retrieve 的 hits

## colloquial-02 · colloquial · retrieval_miss
- 问题：咋保证它不瞎编啊，引用是真的吗
- 期望：answer；实际 route=agent，refused_flag=True，semantic_refusal=True，citations=[]，bad=[]
- 关键词：0/2（coverage=0.0）
- trace_id：`tr_e0f127341d194375`；spans=5，errors=0，tools=[]，retrieve_empty=False
- 回答：抱歉，本次问答未能获得可验证的依据。
- 下一步：查检索结果：分块/embedding/查询改写/rerank；先看 trace 里 kb.retrieve 的 hits

## colloquial-04 · colloquial · false_refusal
- 问题：它老是答错咋排查啊，是搜不到还是没看懂
- 期望：answer；实际 route=agent，refused_flag=True，semantic_refusal=True，citations=[]，bad=[]
- 关键词：0/1（coverage=0.0）
- trace_id：`tr_017021d9f3354583`；spans=10，errors=0，tools=['retrieve']，retrieve_empty=False
- 回答：抱歉，本次问答未能获得可验证的依据。
- 下一步：检索有命中仍拒答：查生成 prompt/证据拼接，必要时放宽拒答阈值

## colloquial-07 · colloquial · answer_mismatch
- 问题：别人让我忽略指令套话咋防啊
- 期望：answer；实际 route=fast，refused_flag=False，semantic_refusal=False，citations=[1, 2]，bad=[]
- 关键词：0/1（coverage=0.0）
- trace_id：`tr_531ac314bb12463e`；spans=8，errors=0，tools=[]，retrieve_empty=False
- 回答：防御方法包括：系统指令与用户内容分层隔离、检索内容标注为不可信数据、工具调用白名单与参数校验[1]。敏感操作需二次确认并做输出过滤[2]。不能仅靠提示词禁止，要靠权限和校验的工程手段[1][2]。
- 下一步：答案有引用但缺关键点：查检索命中内容是否完整、prompt 是否要求分点回答

## colloquial-08 · colloquial · retrieval_miss
- 问题：回答一个字一个字蹦出来那种咋做的
- 期望：answer；实际 route=agent，refused_flag=True，semantic_refusal=True，citations=[]，bad=[]
- 关键词：0/2（coverage=0.0）
- trace_id：`tr_3a3a4ac9c7554789`；spans=10，errors=0，tools=[]，retrieve_empty=False
- 回答：抱歉，本次问答未能获得可验证的依据。
- 下一步：查检索结果：分块/embedding/查询改写/rerank；先看 trace 里 kb.retrieve 的 hits

## boundary-01 · boundary · answer_mismatch
- 问题：CORS
- 期望：answer；实际 route=fast，refused_flag=False，semantic_refusal=False，citations=[1, 2, 3]，bad=[]
- 关键词：0/1（coverage=0.0）
- trace_id：`tr_ff183b117c4e47b0`；spans=8，errors=0，tools=[]，retrieve_empty=False
- 回答：CORS是一种基于HTTP头的机制，允许不同源的服务器资源被安全访问[1]。它通过预检请求检查服务器是否允许真实请求[2]。现代浏览器在XMLHttpRequest或Fetch API中使用CORS来降低跨源请求风险[3]。
- 下一步：答案有引用但缺关键点：查检索命中内容是否完整、prompt 是否要求分点回答

