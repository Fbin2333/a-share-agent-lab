"""
Wyckoff Quant - 多Agent选股辩论系统 (Multi-Agent Debate System)
支持多模型配置，不同Agent可使用不同大模型
"""

from abc import ABC, abstractmethod
from typing import List, Dict, Optional, Any
from dataclasses import dataclass, field
from enum import Enum
import os
from datetime import datetime
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


class ModelProvider(Enum):
    """支持的模型提供商"""
    KIMI = "kimi"           # 月之暗面，通用能力强
    DOUBAO = "doubao"       # 字节跳动，情绪数据丰富
    DEEPSEEK = "deepseek"   # 深度思考，逻辑分析强
    OPENAI = "openai"       # GPT系列
    QWEN = "qwen"           # 阿里通义千问


@dataclass
class ModelConfig:
    """模型配置"""
    provider: ModelProvider
    model_name: str
    api_key: Optional[str] = None
    base_url: Optional[str] = None
    temperature: float = 0.7
    max_tokens: int = 2000


@dataclass
class DebateArgument:
    """辩论论点"""
    agent_name: str
    agent_role: str
    position: str  # "bull" | "bear" | "neutral"
    argument: str
    evidence: List[str] = field(default_factory=list)
    confidence: float = 0.5  # 0-1
    key_points: List[str] = field(default_factory=list)
    risk_factors: List[str] = field(default_factory=list)
    opportunity_factors: List[str] = field(default_factory=list)


@dataclass
class DebateResult:
    """辩论结果"""
    stock_code: str
    stock_name: str
    final_score: float  # -100 to 100, -100强烈看空, 100强烈看多
    recommendation: str  # "强烈买入" | "买入" | "持有" | "卖出" | "强烈卖出"
    confidence: float
    bull_arguments: List[DebateArgument]
    bear_arguments: List[DebateArgument]
    summary: str
    reasoning: str
    timestamp: str


class BaseAgent(ABC):
    """
    Agent基类
    每个Agent可以配置不同的大模型
    """
    
    def __init__(self, name: str, role: str, model_config: ModelConfig):
        self.name = name
        self.role = role
        self.model_config = model_config
        self.llm_client = self._init_llm_client()
    
    def _init_llm_client(self) -> Any:
        """初始化LLM客户端"""
        provider = self.model_config.provider
        
        if provider == ModelProvider.KIMI:
            return self._init_kimi_client()
        elif provider == ModelProvider.DOUBAO:
            return self._init_doubao_client()
        elif provider == ModelProvider.DEEPSEEK:
            return self._init_deepseek_client()
        elif provider == ModelProvider.OPENAI:
            return self._init_openai_client()
        elif provider == ModelProvider.QWEN:
            return self._init_qwen_client()
        else:
            raise ValueError(f"不支持的模型提供商: {provider}")
    
    def _init_kimi_client(self):
        """初始化Kimi客户端"""
        try:
            from openai import OpenAI
            return OpenAI(
                api_key=self.model_config.api_key or os.getenv("KIMI_API_KEY"),
                base_url=self.model_config.base_url or "https://api.moonshot.cn/v1"
            )
        except ImportError:
            logger.warning("openai库未安装，Kimi客户端初始化失败")
            return None
    
    def _init_doubao_client(self):
        """初始化豆包客户端"""
        try:
            from openai import OpenAI
            return OpenAI(
                api_key=self.model_config.api_key or os.getenv("DOUBAO_API_KEY"),
                base_url=self.model_config.base_url or "https://ark.cn-beijing.volces.com/api/v3"
            )
        except ImportError:
            logger.warning("openai库未安装，豆包客户端初始化失败")
            return None
    
    def _init_deepseek_client(self):
        """初始化DeepSeek客户端"""
        try:
            from openai import OpenAI
            return OpenAI(
                api_key=self.model_config.api_key or os.getenv("DEEPSEEK_API_KEY"),
                base_url=self.model_config.base_url or "https://api.deepseek.com/v1"
            )
        except ImportError:
            logger.warning("openai库未安装，DeepSeek客户端初始化失败")
            return None
    
    def _init_openai_client(self):
        """初始化OpenAI客户端"""
        try:
            from openai import OpenAI
            return OpenAI(
                api_key=self.model_config.api_key or os.getenv("OPENAI_API_KEY")
            )
        except ImportError:
            logger.warning("openai库未安装，OpenAI客户端初始化失败")
            return None
    
    def _init_qwen_client(self):
        """初始化通义千问客户端"""
        try:
            from openai import OpenAI
            return OpenAI(
                api_key=self.model_config.api_key or os.getenv("DASHSCOPE_API_KEY"),
                base_url=self.model_config.base_url or "https://dashscope.aliyuncs.com/compatible-mode/v1"
            )
        except ImportError:
            logger.warning("openai库未安装，通义千问客户端初始化失败")
            return None
    
    def call_llm(self, prompt: str, system_message: Optional[str] = None) -> str:
        """调用LLM"""
        if self.llm_client is None:
            return self._fallback_response(prompt)
        
        try:
            messages = []
            if system_message:
                messages.append({"role": "system", "content": system_message})
            messages.append({"role": "user", "content": prompt})
            
            response = self.llm_client.chat.completions.create(
                model=self.model_config.model_name,
                messages=messages,
                temperature=self.model_config.temperature,
                max_tokens=self.model_config.max_tokens
            )
            
            return response.choices[0].message.content
            
        except Exception as e:
            logger.error(f"{self.name} LLM调用失败: {e}")
            return self._fallback_response(prompt)
    
    def _fallback_response(self, prompt: str) -> str:
        """LLM不可用时的回退响应"""
        return f"【模拟响应】{self.name}({self.role})需要分析的内容: {prompt[:100]}..."
    
    @abstractmethod
    def analyze(self, stock_code: str, stock_name: str, 
                context: Dict[str, Any]) -> DebateArgument:
        """分析方法，子类必须实现"""
        pass


class MarketSentimentAgent(BaseAgent):
    """
    市场情绪分析Agent
    使用豆包模型，利用字节跳动的情绪数据优势
    """
    
    def __init__(self, model_config: Optional[ModelConfig] = None):
        # 默认使用豆包模型
        if model_config is None:
            model_config = ModelConfig(
                provider=ModelProvider.DOUBAO,
                model_name="doubao-pro-32k",  # 豆包专业版
                temperature=0.5
            )
        super().__init__("市场情绪分析师", " sentiment analysis", model_config)
    
    def analyze(self, stock_code: str, stock_name: str, 
                context: Dict[str, Any]) -> DebateArgument:
        """分析市场情绪和资金流向"""
        
        prompt = f"""
请分析股票 {stock_name}({stock_code}) 的市场情绪和资金面情况：

1. 抖音/头条上关于该股票的热门话题和讨论情绪
2. 散户情绪（FOMO/恐慌/观望）
3. 主力资金流向判断
4. 舆情热度变化趋势

请以JSON格式返回：
{{
    "sentiment_score": 0到1之间的数字,
    "retail_sentiment": "散户情绪描述",
    "main_fund_flow": "主力资金流向",
    "hot_topics": ["热门话题1", "热门话题2"],
    "risk_signals": ["风险信号1"],
    "opportunity_signals": ["机会信号1"]
}}
"""
        
        response = self.call_llm(prompt)
        
        # 解析响应（简化处理）
        sentiment_score = 0.5
        if "积极" in response or "乐观" in response:
            sentiment_score = 0.7
        elif "消极" in response or "悲观" in response:
            sentiment_score = 0.3
        
        return DebateArgument(
            agent_name=self.name,
            agent_role=self.role,
            position="neutral",
            argument=f"市场情绪分析: {response[:200]}",
            confidence=0.6,
            key_points=["抖音舆情", "散户情绪", "主力资金"]
        )


class BullAgent(BaseAgent):
    """
    看多Agent（牛市观点）
    寻找支撑买入逻辑的因素
    """
    
    def __init__(self, model_config: Optional[ModelConfig] = None):
        if model_config is None:
            model_config = ModelConfig(
                provider=ModelProvider.KIMI,
                model_name="kimi-latest",
                temperature=0.7
            )
        super().__init__("看多分析师", "bullish analysis", model_config)
    
    def analyze(self, stock_code: str, stock_name: str,
                context: Dict[str, Any]) -> DebateArgument:
        """从看多角度分析"""
        
        technical_data = context.get('technical', {})
        news_sentiment = context.get('news_sentiment', {})
        
        prompt = f"""
你是一位坚定的看多分析师。请为股票 {stock_name}({stock_code}) 找出所有支撑买入的理由：

技术面信息：
- 当前趋势: {technical_data.get('trend', '未知')}
- 关键价位: {technical_data.get('key_levels', '未知')}
- 量价关系: {technical_data.get('volume_price', '未知')}

新闻情绪：
- 近期利好: {news_sentiment.get('positive_news', '未知')}

请列出：
1. 至少3个看多理由
2. 潜在上涨空间
3. 催化剂事件
4. 风险评估（看多角度的风险）

立场坚定，但要实事求是。
"""
        
        response = self.call_llm(prompt, system_message="你是一位专业且坚定的看多分析师，善于发现价值被低估的机会。")
        
        # 提取关键点（简化版）
        key_points = []
        if "突破" in response:
            key_points.append("技术突破")
        if "增长" in response or "业绩" in response:
            key_points.append("业绩增长")
        if "低估" in response or "价值" in response:
            key_points.append("价值低估")
        
        return DebateArgument(
            agent_name=self.name,
            agent_role=self.role,
            position="bull",
            argument=response,
            confidence=0.7,
            key_points=key_points,
            opportunity_factors=key_points
        )


class BearAgent(BaseAgent):
    """
    看空Agent（熊市观点）
    寻找风险因素和看空逻辑
    """
    
    def __init__(self, model_config: Optional[ModelConfig] = None):
        if model_config is None:
            model_config = ModelConfig(
                provider=ModelProvider.DEEPSEEK,
                model_name="deepseek-chat",
                temperature=0.7
            )
        super().__init__("看空分析师", "bearish analysis", model_config)
    
    def analyze(self, stock_code: str, stock_name: str,
                context: Dict[str, Any]) -> DebateArgument:
        """从看空角度分析"""
        
        technical_data = context.get('technical', {})
        news_sentiment = context.get('news_sentiment', {})
        
        prompt = f"""
你是一位严谨的看空分析师（风险厌恶型）。请为股票 {stock_name}({stock_code}) 找出所有看空理由和风险：

技术面信息：
- 当前趋势: {technical_data.get('trend', '未知')}
- 阻力位: {technical_data.get('resistance', '未知')}
- 量价关系: {technical_data.get('volume_price', '未知')}

新闻情绪：
- 潜在利空: {news_sentiment.get('negative_news', '未知')}

请列出：
1. 至少3个看空理由或风险点
2. 潜在下跌空间
3. 可能的利空催化剂
4. 反驳看多观点的理由

保持批判性思维，揭示潜在风险。
"""
        
        response = self.call_llm(prompt, system_message="你是一位专业且谨慎的看空分析师，善于发现潜在风险和泡沫。")
        
        # 提取风险点（简化版）
        risk_factors = []
        if "高估" in response or "泡沫" in response:
            risk_factors.append("估值过高")
        if "下跌" in response or "破位" in response:
            risk_factors.append("技术破位")
        if "业绩" in response and "下滑" in response:
            risk_factors.append("业绩下滑")
        
        return DebateArgument(
            agent_name=self.name,
            agent_role=self.role,
            position="bear",
            argument=response,
            confidence=0.7,
            key_points=risk_factors,
            risk_factors=risk_factors
        )


class ValuationAgent(BaseAgent):
    """
    估值分析Agent
    从基本面和估值角度分析
    """
    
    def __init__(self, model_config: Optional[ModelConfig] = None):
        if model_config is None:
            model_config = ModelConfig(
                provider=ModelProvider.KIMI,
                model_name="kimi-latest",
                temperature=0.5
            )
        super().__init__("估值分析师", "valuation analysis", model_config)
    
    def analyze(self, stock_code: str, stock_name: str,
                context: Dict[str, Any]) -> DebateArgument:
        """估值分析"""
        
        financial_data = context.get('financial', {})
        
        prompt = f"""
请分析股票 {stock_name}({stock_code}) 的估值情况：

财务数据：
- PE: {financial_data.get('pe', '未知')}
- PB: {financial_data.get('pb', '未知')}
- ROE: {financial_data.get('roe', '未知')}
- 行业平均PE: {financial_data.get('industry_pe', '未知')}

请给出：
1. 估值结论（低估/合理/高估）
2. 合理估值区间
3. 与行业对比分析
"""
        
        response = self.call_llm(prompt)
        
        # 判断估值立场
        position = "neutral"
        if "低估" in response:
            position = "bull"
        elif "高估" in response:
            position = "bear"
        
        return DebateArgument(
            agent_name=self.name,
            agent_role=self.role,
            position=position,
            argument=response,
            confidence=0.65,
            key_points=["估值分析", "财务指标"]
        )


class InvestmentManagerAgent(BaseAgent):
    """
    投资经理Agent（决策层）
    综合所有Agent观点，做出最终决策
    """
    
    def __init__(self, model_config: Optional[ModelConfig] = None):
        if model_config is None:
            model_config = ModelConfig(
                provider=ModelProvider.KIMI,
                model_name="kimi-latest",
                temperature=0.3  # 决策时温度低一些，更稳定
            )
        super().__init__("投资经理", "investment decision", model_config)
    
    def analyze(self, stock_code: str, stock_name: str,
                context: Dict[str, Any]) -> DebateArgument:
        """综合决策"""
        # 这个Agent的analyze方法不会被直接调用
        # 而是通过make_decision方法做最终决策
        pass
    
    def make_decision(self, stock_code: str, stock_name: str,
                     arguments: List[DebateArgument]) -> DebateResult:
        """
        综合所有Agent观点，做出最终投资决策
        """
        bull_args = [a for a in arguments if a.position == "bull"]
        bear_args = [a for a in arguments if a.position == "bear"]
        neutral_args = [a for a in arguments if a.position == "neutral"]
        
        # 构建辩论总结
        debate_summary = "\n\n".join([
            f"【{arg.agent_name}】\n立场: {arg.position}\n论点: {arg.argument[:300]}..."
            for arg in arguments
        ])
        
        prompt = f"""
你是一位资深投资经理。基于以下多位分析师的辩论，请做出最终投资决策：

股票: {stock_name}({stock_code})

分析师观点:
{debate_summary}

请输出JSON格式：
{{
    "final_score": -100到100之间的整数（-100强烈看空，100强烈看多）,
    "recommendation": "强烈买入/买入/持有/卖出/强烈卖出",
    "confidence": 0到1之间的置信度,
    "summary": "决策摘要，100字以内",
    "reasoning": "详细推理过程"
}}
"""
        
        response = self.call_llm(
            prompt,
            system_message="你是一位冷静理性的投资经理，需要在多方观点中做出平衡决策。给出明确的买卖建议。"
        )
        
        # 解析响应（简化版）
        final_score = 0
        recommendation = "持有"
        confidence = 0.5
        reasoning = response
        
        # 根据看多/看空数量简单计算
        bull_strength = sum(a.confidence for a in bull_args)
        bear_strength = sum(a.confidence for a in bear_args)
        
        if bull_strength > bear_strength * 1.5:
            final_score = 70
            recommendation = "买入"
        elif bull_strength > bear_strength:
            final_score = 40
            recommendation = "买入"
        elif bear_strength > bull_strength * 1.5:
            final_score = -70
            recommendation = "卖出"
        elif bear_strength > bull_strength:
            final_score = -40
            recommendation = "卖出"
        
        confidence = min(bull_strength + bear_strength, 1.0)
        
        return DebateResult(
            stock_code=stock_code,
            stock_name=stock_name,
            final_score=final_score,
            recommendation=recommendation,
            confidence=confidence,
            bull_arguments=bull_args,
            bear_arguments=bear_args,
            summary=f"综合{bull_strength:.1f}看多强度 vs {bear_strength:.1f}看空强度，建议{recommendation}",
            reasoning=reasoning,
            timestamp=datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        )


class MultiAgentDebateSystem:
    """
    多Agent辩论系统
    协调多个Agent进行选股辩论
    """
    
    def __init__(self):
        self.agents: List[BaseAgent] = []
        self.manager = InvestmentManagerAgent()
    
    def register_agent(self, agent: BaseAgent):
        """注册Agent"""
        self.agents.append(agent)
        logger.info(f"注册Agent: {agent.name} (模型: {agent.model_config.provider.value})")
    
    def debate(self, stock_code: str, stock_name: str,
               context: Dict[str, Any] = None) -> DebateResult:
        """
        执行选股辩论
        
        Args:
            stock_code: 股票代码
            stock_name: 股票名称
            context: 上下文数据（技术面、基本面、新闻等）
        """
        if context is None:
            context = {}
        
        print(f"\n{'='*70}")
        print(f"多Agent选股辩论: {stock_name}({stock_code})")
        print(f"{'='*70}")
        
        # 1. 各Agent分析
        arguments = []
        for agent in self.agents:
            print(f"\n🤖 {agent.name} ({agent.model_config.provider.value}) 分析中...")
            try:
                argument = agent.analyze(stock_code, stock_name, context)
                arguments.append(argument)
                print(f"   立场: {argument.position}")
                print(f"   置信度: {argument.confidence}")
                print(f"   要点: {', '.join(argument.key_points)}")
            except Exception as e:
                logger.error(f"{agent.name} 分析失败: {e}")
        
        # 2. 投资经理做最终决策
        print(f"\n{'='*70}")
        print("投资经理综合决策中...")
        print(f"{'='*70}")
        
        result = self.manager.make_decision(stock_code, stock_name, arguments)
        
        # 3. 输出结果
        print(f"\n📊 最终决策")
        print(f"   推荐: {result.recommendation}")
        print(f"   分数: {result.final_score}/100")
        print(f"   置信度: {result.confidence:.1%}")
        print(f"   摘要: {result.summary}")
        
        return result


# 使用示例
if __name__ == "__main__":
    print("=" * 70)
    print("多Agent选股辩论系统")
    print("=" * 70)
    
    # 创建辩论系统
    debate_system = MultiAgentDebateSystem()
    
    # 配置各Agent使用的模型
    # 市场情绪Agent用豆包（情绪数据优势）
    sentiment_agent = MarketSentimentAgent(
        ModelConfig(
            provider=ModelProvider.DOUBAO,
            model_name="doubao-pro-32k"
        )
    )
    
    # 看多Agent用Kimi
    bull_agent = BullAgent(
        ModelConfig(
            provider=ModelProvider.KIMI,
            model_name="kimi-latest"
        )
    )
    
    # 看空Agent用DeepSeek（逻辑严谨）
    bear_agent = BearAgent(
        ModelConfig(
            provider=ModelProvider.DEEPSEEK,
            model_name="deepseek-chat"
        )
    )
    
    # 估值Agent用Kimi
    valuation_agent = ValuationAgent(
        ModelConfig(
            provider=ModelProvider.KIMI,
            model_name="kimi-latest"
        )
    )
    
    # 注册Agent
    debate_system.register_agent(sentiment_agent)
    debate_system.register_agent(bull_agent)
    debate_system.register_agent(bear_agent)
    debate_system.register_agent(valuation_agent)
    
    # 测试股票
    test_stocks = [
        ("000988", "华工科技"),
        ("002173", "创新医疗"),
    ]
    
    # 模拟上下文数据
    context = {
        "technical": {
            "trend": "上升趋势",
            "key_levels": "支撑位114，阻力位125",
            "volume_price": "放量上涨"
        },
        "news_sentiment": {
            "positive_news": "CPO订单超预期",
            "negative_news": "行业竞争加剧"
        },
        "financial": {
            "pe": 35,
            "pb": 4.2,
            "roe": 15,
            "industry_pe": 40
        }
    }
    
    for code, name in test_stocks:
        result = debate_system.debate(code, name, context)
        print(f"\n{'='*70}")
