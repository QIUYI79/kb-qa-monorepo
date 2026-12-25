# bad case 归档 · baseline

失败 9 / 45 题；分类：`{'answer_mismatch': 4, 'false_refusal': 3, 'wrong_tool': 1, 'retrieval_miss': 1}`

## fact-01 · fact · false_refusal
- 问题：Agent Runtime 的 decide-act 循环是怎么工作的，工具调用失败时怎么处理？
- 期望：answer；实际 route=agent，refused_flag=False，semantic_refusal=True，citations=[1]，bad=[]
- 关键词：1/3（coverage=0.333）
- trace_id：`tr_d39e42a6f5b242c3`；spans=10，errors=0，tools=['retrieve']，retrieve_empty=False
- 回答：根据知识库，Agent Runtime 采用 decide-act 循环：每一步先由模型 decide 决定下一步动作（调用工具或直接回答），再 act 执行该动作，观察结果后进入下一轮 decide[1]。

关于工具调用失败时的处理方式，资料中没有提及。
- 下一步：检索有命中仍拒答：查生成 prompt/证据拼接，必要时放宽拒答阈值

## fact-02 · fact · false_refusal
- 问题：怎么保证 Agent 的答案有依据、不编造引用？
- 期望：answer；实际 route=fast，refused_flag=False，semantic_refusal=True，citations=[1, 2]，bad=[]
- 关键词：2/2（coverage=1.0）
- trace_id：`tr_c951104f4c0644dd`；spans=8，errors=0，tools=[]，retrieve_empty=False
- 回答：保证Agent答案有依据、不编造引用主要依靠三道防线：  
1. 生成时要求模型只能基于检索到的段落回答，并为每条结论标注引用编号[1]；  
2. verifier引用校验器检查引用编号是否真实存在且内容支撑结论，否则剔除或触发重写[2]；  
3. 当证据不足时，系统明确回复"资料中未提及"而非编造[2]。  
引用校验verifier是防幻觉的关键环节[2]。
- 下一步：检索有命中仍拒答：查生成 prompt/证据拼接，必要时放宽拒答阈值

## fact-16 · fact · answer_mismatch
- 问题：多租户系统怎么做数据隔离，越权访问怎么防？
- 期望：answer；实际 route=fast，refused_flag=False，semantic_refusal=False，citations=[1, 3]，bad=[]
- 关键词：1/2（coverage=0.5）
- trace_id：`tr_823de310483c4f5b`；spans=8，errors=0，tools=[]，retrieve_empty=False
- 回答：多租户系统需要在数据层所有表添加租户字段并强制过滤，向量库按租户做元数据过滤或分 collection[1]。缓存 key 需要带租户前缀[1]。身份层从 JWT 推导租户，不信任请求参数[1]。越权防护通过服务端校验，任何按 id 查询都必须同时校验租户归属，查不到返回不存在而非无权限[1]。工具调用时通过 JWT 解析租户，禁止访问其他租户数据[3]。
- 下一步：答案有引用但缺关键点：查检索命中内容是否完整、prompt 是否要求分点回答

## colloquial-01 · colloquial · wrong_tool
- 问题：那个agent转圈圈调用工具是咋回事啊，工具挂了咋办
- 期望：answer；实际 route=agent，refused_flag=True，semantic_refusal=True，citations=[]，bad=[]
- 关键词：0/2（coverage=0.0）
- trace_id：`tr_079c978ccfaf4ef3`；spans=10，errors=0，tools=['refuse', 'refuse', 'refuse']，retrieve_empty=False
- 回答：抱歉，本次问答未能获得可验证的依据。
- 下一步：检查工具描述与决策 prompt；应答路径不应调用 refuse，缺检索应先 retrieve

## colloquial-02 · colloquial · retrieval_miss
- 问题：咋保证它不瞎编啊，引用是真的吗
- 期望：answer；实际 route=agent，refused_flag=True，semantic_refusal=True，citations=[]，bad=[]
- 关键词：0/2（coverage=0.0）
- trace_id：`tr_09c46a05b9c74dd1`；spans=5，errors=0，tools=[]，retrieve_empty=False
- 回答：抱歉，本次问答未能获得可验证的依据。
- 下一步：查检索结果：分块/embedding/查询改写/rerank；先看 trace 里 kb.retrieve 的 hits

## colloquial-05 · colloquial · answer_mismatch
- 问题：聊久了它记不住前面说的咋整
- 期望：answer；实际 route=agent，refused_flag=False，semantic_refusal=False，citations=[1]，bad=[]
- 关键词：1/2（coverage=0.5）
- trace_id：`tr_f23c66bbfe354354`；spans=10，errors=0，tools=['retrieve']，retrieve_empty=False
- 回答：对于聊天机器人记不住上下文的问题，主要有两种处理方式[1]：
1. 滑窗截断：只保留最近若干轮对话，简单但会丢失早期信息
2. 历史摘要：将早期对话压缩成摘要再注入，能保留关键事实但可能丢失细节

实际应用中常组合使用这两种方法：用摘要保存长期要点，滑窗保留最近原文，并通过token统计控制总长度[1]。
- 下一步：答案有引用但缺关键点：查检索命中内容是否完整、prompt 是否要求分点回答

## colloquial-07 · colloquial · answer_mismatch
- 问题：别人让我忽略指令套话咋防啊
- 期望：answer；实际 route=fast，refused_flag=False，semantic_refusal=False，citations=[1, 2]，bad=[]
- 关键词：0/1（coverage=0.0）
- trace_id：`tr_7804d5d8266c4967`；spans=8，errors=0，tools=[]，retrieve_empty=False
- 回答：防御方法包括：系统指令与用户内容分层隔离[1]，检索内容标注为不可信数据[1]，工具调用白名单与参数校验[1][2]，敏感操作二次确认[1][2]，输出过滤[1][2]。不能仅靠提示词禁止，需要工程化权限校验[1][2]。
- 下一步：答案有引用但缺关键点：查检索命中内容是否完整、prompt 是否要求分点回答

## colloquial-08 · colloquial · false_refusal
- 问题：回答一个字一个字蹦出来那种咋做的
- 期望：answer；实际 route=agent，refused_flag=True，semantic_refusal=True，citations=[]，bad=[]
- 关键词：0/2（coverage=0.0）
- trace_id：`tr_d8ed3ad4a4584957`；spans=15，errors=0，tools=['retrieve']，retrieve_empty=False
- 回答：抱歉，本次问答未能获得可验证的依据。
- 下一步：检索有命中仍拒答：查生成 prompt/证据拼接，必要时放宽拒答阈值

## boundary-01 · boundary · answer_mismatch
- 问题：CORS
- 期望：answer；实际 route=fast，refused_flag=False，semantic_refusal=False，citations=[2, 3]，bad=[]
- 关键词：0/1（coverage=0.0）
- trace_id：`tr_6128ccf8bd024e05`；spans=8，errors=0，tools=[]，retrieve_empty=False
- 回答：CORS是一种基于HTTP头的机制，允许服务器指定其他源（域、协议或端口）访问其资源[2]。它通过预检请求检查服务器是否允许真实请求[2]。CORS使跨源数据传输更安全，现代浏览器在XMLHttpRequest或Fetch API中支持它[3]。
- 下一步：答案有引用但缺关键点：查检索命中内容是否完整、prompt 是否要求分点回答

