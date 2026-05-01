from __future__ import annotations

CAPABILITY_KEYS = [
    'vision',
    'ocr',
    'audio_understanding',
    'reasoning',
    'planning',
    'tool_use',
    'coding',
    'multimodal_fusion',
    'long_context',
    'realtime',
    'compute_strength',
]

ALL_REQUIREMENT_KEYS = CAPABILITY_KEYS + ['privacy', 'cost', 'data_volume', 'safety']

TASK_SIGNAL_KEYWORDS = {
    'vision': [
        'image', 'images', 'video', 'camera', 'scene', 'photo', 'visual', 'vision', 'ocr', 'picture', 'screenshot',
        '图片', '图像', '视频', '视觉', '拍照', '影像', '画面', '截图', '屏幕', '监控', '摄像头', '视频流', '多模态',
    ],
    'ocr': [
        'ocr', 'scan', 'receipt', 'invoice', 'form', 'document image', 'table in image',
        '文字识别', '票据', '发票', '表格识别', '扫描件', '处方', '病历单', '化验单', '单据', '合同扫描',
    ],
    'audio_understanding': [
        'audio', 'speech', 'voice', 'transcript', 'microphone', 'speaker', 'listen', 'meeting audio', 'asr', 'stt',
        '音频', '语音', '说话', '麦克风', '实时语音', '语音问答', '语音识别', '会议录音', '转写', '口语',
    ],
    'reasoning': [
        'analyze', 'reason', 'solve', 'diagnose', 'decide', 'question answering', 'qa', 'inference',
        '分析', '推理', '判断', '诊断', '问答', '理解', '解释', '初步建议', '归因', '审阅',
    ],
    'planning': [
        'plan', 'strategy', 'workflow', 'schedule', 'steps', 'act', 'control',
        '规划', '策略', '流程', '调度', '步骤', '控制', '抓取', '执行计划', '动作方案',
    ],
    'tool_use': [
        'tool', 'api', 'actuator', 'robot', 'call function', 'execute command',
        '工具调用', 'api调用', '机械臂', '执行命令', '函数调用', '控制设备', '下发指令',
    ],
    'coding': [
        'code', 'program', 'repo', 'repository', 'bug', 'commit',
        '代码', '编程', '仓库', '调试', '补丁', '函数',
    ],
    'multimodal_fusion': [
        'multimodal', 'combine image and text', 'combine speech and text',
        '多模态', '图文结合', '语音加文本', '音视频联合',
    ],
    'long_context': [
        'long document', 'long context', 'many pages', 'large report', 'multiple files', 'batch documents',
        '长文档', '长上下文', '多页', '大报告', '大量文件', '多文件', '批量文档', '知识库', '档案',
    ],
    'realtime': [
        'real-time', 'realtime', 'interactive', 'low latency', 'instant', 'streaming',
        '实时', '交互式', '低时延', '秒级', '立即', '流式', '在线',
    ],
    'privacy': [
        'private', 'confidential', 'sensitive', 'local only', 'on-prem', 'enterprise internal', 'government', 'bank', 'banking', 'finance', 'medical',
        '隐私', '保密', '敏感', '仅本地', '内网', '本地部署', '公司内部', '企业内部', '政府', '政务', '银行', '金融', '医疗', '患者', '合同', '招投标', '机密',
    ],
    'cost': [
        'cheap', 'budget', 'low cost', 'token', 'token fee', 'save money', 'cost sensitive', 'many users', 'high concurrency',
        '便宜', '预算', '低成本', 'token费用', '省钱', '尽量降低费用', '控制成本', '大量用户', '高并发', '规模化', '长期运行',
    ],
    'data_volume': [
        'stream', 'continuous', 'video', 'batch', 'high resolution', 'many files', 'large file', 'upload', 'bandwidth', 'weak network',
        '流式', '连续', '视频流', '批量', '高分辨率', '大量文件', '大文件', '上传', '带宽', '弱网', '传输', '海量', '监控视频',
    ],
    'safety': [
        'safe', 'critical', 'high-stakes', 'medical', 'surgery', 'robot', 'sensitive', 'healthcare', 'patient',
        '安全', '高风险', '关键', '医疗', '机械臂', '敏感', '患者', '医院', '风控', '合规',
    ],
}

FALLBACK_SIGNALS = {
    'vision': 0.10,
    'ocr': 0.05,
    'audio_understanding': 0.05,
    'reasoning': 0.55,
    'planning': 0.35,
    'tool_use': 0.10,
    'coding': 0.05,
    'multimodal_fusion': 0.10,
    'long_context': 0.20,
    'realtime': 0.35,
    'compute_strength': 0.35,
    'privacy': 0.30,
    'cost': 0.30,
    'data_volume': 0.25,
    'safety': 0.20,
}

OPERATION_FAMILIES = {
    'ingest': ['输入采集', '接收原始输入', '预处理输入'],
    'perception': ['识别原始输入', '转录或视觉理解', '抽取关键信息'],
    'compression': ['长上下文压缩', '分块归纳', '信息压缩'],
    'retrieval': ['检索候选上下文', '选择相关片段', '路由到后续阶段'],
    'reasoning': ['理解约束', '推理目标', '分析上下文'],
    'planning': ['生成步骤方案', '形成执行策略', '分配子任务'],
    'generation': ['组织最终回答', '总结输出', '生成可交付结果'],
    'verification': ['做一致性检查', '风险校验', '闭环确认'],
}
