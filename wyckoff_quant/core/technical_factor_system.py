"""
Wyckoff Quant - 技术指标因子评分与龙头识别系统 v2.0
基于可复现的技术指标，而非主观描述

核心设计理念转变：
- v1.0: 基于选股逻辑描述评分（如"CPO龙头，Spring形态"）→ 不可复现
- v2.0: 基于技术指标因子评分（如"突破20日均线+放量+板块领涨"）→ 可复现

参考架构：
- SIRIUS (Stanford): 轨迹评估 → 成功模式学习 → 失败反馈再生 → 迭代优化
- R&D-Agent(Q) (Microsoft): Research → Development → Feedback → 迭代
- FinAgent: 工具使用 + 记忆 + 反思 → 自我改进
"""

import json
import os
from datetime import datetime
from typing import Dict, List, Any
from dataclasses import dataclass, asdict
from enum import Enum
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# ==================== 1. 技术指标因子定义 ====================

class TechnicalFactorType(Enum):
    """技术指标因子类型 - 可复现、可量化"""
    # 趋势类
    TREND_MA_CROSS = "均线金叉"           # 5日/10日均线金叉
    TREND_MA_SUPPORT = "均线支撑"         # 价格站在MA20/MA60上
    TREND_BREAKOUT = "价格突破"           # 突破前期高点/平台
    
    # 量能类
    VOLUME_EXPANSION = "放量"             # 成交量 > 5日均量 × 1.5
    VOLUME_CONTRACT = "缩量"              # 成交量 < 5日均量 × 0.8
    VOLUME_PRICE_DIVERGENCE = "量价背离"  # 价涨量缩/价跌量增
    
    # 动量类
    MOMENTUM_RSI = "RSI动量"              # RSI(14) > 50 且上升
    MOMENTUM_MACD = "MACD动量"            # MACD金叉且在零轴上
    MOMENTUM_UP_TREND = "上升趋势"        # 高点/低点都在抬高
    
    # 龙头类 - 板块相对强度
    LEADER_SECTOR_RS = "板块相对强度"     # 个股涨幅 > 板块平均 × 1.2
    LEADER_VOLUME_RANK = "板块量能排名"   # 成交量板块前10%
    LEADER_CONTINUITY = "领涨持续性"      # 连续3日跑赢板块


@dataclass
class TechnicalFactor:
    """技术指标因子实例"""
    factor_type: TechnicalFactorType
    factor_name: str
    value: float                      # 因子数值（如突破幅度3.5%）
    is_triggered: bool                # 是否触发
    confidence: float                 # 置信度 0-1
    params: Dict[str, Any]            # 参数（如MA周期、阈值等）
    
    def to_dict(self) -> Dict:
        return {
            "factor_type": self.factor_type.value,
            "factor_name": self.factor_name,
            "value": self.value,
            "is_triggered": self.is_triggered,
            "confidence": self.confidence,
            "params": self.params
        }


# ==================== 2. 龙头评分系统 ====================

@dataclass
class LeaderScore:
    """个股龙头评分"""
    stock_code: str
    stock_name: str
    sector_name: str                  # 所属板块
    
    # 三强评分（参考：最强龙头选股公式）
    trend_strength: float = 0.0       # 趋势强度（均线排列、突破）
    capital_strength: float = 0.0     # 资金强度（主力资金流入、成交量）
    popularity_strength: float = 0.0  # 人气强度（换手率、相对板块涨幅）
    
    # 综合龙头分
    leader_score: float = 0.0
    leader_rank: int = 0              # 在板块中的排名
    is_leader: bool = False           # 是否为板块龙头
    
    # 因子详情
    triggered_factors: List[TechnicalFactor] = None
    
    def __post_init__(self):
        if self.triggered_factors is None:
            self.triggered_factors = []
    
    def calculate_total(self):
        """计算综合龙头分 - 三强加权"""
        self.leader_score = (
            self.trend_strength * 0.35 +
            self.capital_strength * 0.35 +
            self.popularity_strength * 0.30
        )


class LeaderIdentificationSystem:
    """
    龙头识别系统
    不依赖"逻辑描述"，而是基于客观技术指标识别板块龙头
    """
    
    def __init__(self):
        self.sector_data: Dict[str, List[Dict]] = {}  # 板块内所有股票数据
    
    def calculate_relative_strength(self, stock_return: float, sector_return: float) -> float:
        """
        计算相对强度 RS = 个股涨幅 / 板块涨幅
        RS > 1.2 表示个股显著强于板块
        """
        if sector_return == 0:
            return 1.0
        return stock_return / sector_return
    
    def identify_leaders(self, sector_name: str, stocks_data: List[Dict]) -> List[LeaderScore]:
        """
        识别板块内的龙头股
        
        Args:
            sector_name: 板块名称（如"CPO"、"光模块"）
            stocks_data: 板块内股票列表，每项包含技术指标数据
        """
        scores = []
        
        # 计算板块平均涨幅
        sector_avg_return = sum(s.get('period_return', 0) for s in stocks_data) / len(stocks_data)
        
        for stock in stocks_data:
            code = stock['code']
            name = stock['name']
            
            leader = LeaderScore(
                stock_code=code,
                stock_name=name,
                sector_name=sector_name
            )
            
            # ===== 趋势强度计算 =====
            trend_factors = []
            
            # MA多头排列 (5>10>20>60)
            ma5, ma10, ma20, ma60 = stock.get('ma5', 0), stock.get('ma10', 0), stock.get('ma20', 0), stock.get('ma60', 0)
            if ma5 > ma10 > ma20 > ma60:
                trend_factors.append(TechnicalFactor(
                    factor_type=TechnicalFactorType.TREND_MA_CROSS,
                    factor_name="MA多头排列",
                    value=1.0,
                    is_triggered=True,
                    confidence=0.9,
                    params={"ma5": ma5, "ma10": ma10, "ma20": ma20, "ma60": ma60}
                ))
                leader.trend_strength += 30
            
            # 价格突破
            current_price = stock.get('close', 0)
            high_20 = stock.get('high_20', 0)
            if high_20 > 0 and current_price > high_20 * 0.98:  # 接近或突破20日高点
                breakout_pct = (current_price - high_20) / high_20 * 100
                trend_factors.append(TechnicalFactor(
                    factor_type=TechnicalFactorType.TREND_BREAKOUT,
                    factor_name="突破20日高点",
                    value=breakout_pct,
                    is_triggered=True,
                    confidence=min(0.5 + abs(breakout_pct)/10, 0.95),
                    params={"current": current_price, "high_20": high_20}
                ))
                leader.trend_strength += 20 + min(breakout_pct, 20)
            
            # ===== 资金强度计算 =====
            capital_factors = []
            
            # 放量
            volume = stock.get('volume', 0)
            volume_ma5 = stock.get('volume_ma5', 1)
            volume_ratio = volume / volume_ma5 if volume_ma5 > 0 else 1
            if volume_ratio > 1.5:
                capital_factors.append(TechnicalFactor(
                    factor_type=TechnicalFactorType.VOLUME_EXPANSION,
                    factor_name="放量",
                    value=volume_ratio,
                    is_triggered=True,
                    confidence=min(0.5 + (volume_ratio-1.5)/3, 0.95),
                    params={"volume": volume, "volume_ma5": volume_ma5}
                ))
                leader.capital_strength += 20 + min((volume_ratio-1.5)*10, 30)
            
            # 主力资金流入（如果有数据）
            main_inflow = stock.get('main_inflow', 0)  # 万元
            if main_inflow > 1000:  # 净流入1000万以上
                capital_factors.append(TechnicalFactor(
                    factor_type=TechnicalFactorType.VOLUME_EXPANSION,
                    factor_name="主力资金流入",
                    value=main_inflow,
                    is_triggered=True,
                    confidence=0.8,
                    params={"inflow": main_inflow}
                ))
                leader.capital_strength += 25
            
            # ===== 人气强度计算 =====
            popularity_factors = []
            
            # 相对板块强度
            stock_return = stock.get('period_return', 0)
            rs = self.calculate_relative_strength(stock_return, sector_avg_return)
            if rs > 1.2:  # 显著强于板块
                popularity_factors.append(TechnicalFactor(
                    factor_type=TechnicalFactorType.LEADER_SECTOR_RS,
                    factor_name="板块相对强度",
                    value=rs,
                    is_triggered=True,
                    confidence=min(0.5 + (rs-1.2)*0.5, 0.95),
                    params={"stock_return": stock_return, "sector_return": sector_avg_return}
                ))
                leader.popularity_strength += 30 + min((rs-1.2)*20, 30)
            
            # 换手率
            turnover = stock.get('turnover', 0)  # 换手率%
            if turnover > 5:  # 活跃
                popularity_factors.append(TechnicalFactor(
                    factor_type=TechnicalFactorType.MOMENTUM_RSI,
                    factor_name="高换手活跃",
                    value=turnover,
                    is_triggered=True,
                    confidence=min(0.5 + turnover/20, 0.9),
                    params={"turnover": turnover}
                ))
                leader.popularity_strength += 15 + min(turnover, 20)
            
            # 合并所有因子
            leader.triggered_factors = trend_factors + capital_factors + popularity_factors
            leader.calculate_total()
            scores.append(leader)
        
        # 排序并确定龙头
        scores.sort(key=lambda x: x.leader_score, reverse=True)
        for i, s in enumerate(scores):
            s.leader_rank = i + 1
            s.is_leader = (i < 3)  # 前3名为龙头
        
        return scores


# ==================== 3. 技术指标因子评分系统（替代原策略评分） ====================

@dataclass
class FactorPerformance:
    """因子绩效记录"""
    factor_type: TechnicalFactorType
    factor_params: Dict[str, Any]      # 因子参数（如MA周期）
    
    # 统计指标
    total_signals: int = 0             # 总信号次数
    win_count: int = 0                 # 盈利次数
    loss_count: int = 0                # 亏损次数
    avg_return: float = 0.0            # 平均收益
    win_rate: float = 0.0              # 胜率
    
    # 评分
    factor_score: float = 1.0          # 因子评分（动态调整）
    reliability: float = 0.5           # 可靠性 0-1
    
    # 历史记录
    signal_history: List[Dict] = None
    
    def __post_init__(self):
        if self.signal_history is None:
            self.signal_history = []
    
    def update_performance(self, return_pct: float):
        """更新因子绩效"""
        self.total_signals += 1
        if return_pct > 0:
            self.win_count += 1
        else:
            self.loss_count += 1
        
        # 更新平均收益
        self.avg_return = (self.avg_return * (self.total_signals - 1) + return_pct) / self.total_signals
        self.win_rate = self.win_count / self.total_signals if self.total_signals > 0 else 0
        
        # 更新因子评分（参考SIRIUS：成功模式加分，失败减分）
        if return_pct > 5:      # 大幅盈利 +0.3
            self.factor_score = min(2.5, self.factor_score + 0.3)
        elif return_pct > 2:    # 小幅盈利 +0.2
            self.factor_score = min(2.5, self.factor_score + 0.2)
        elif return_pct > -1:   # 平盘 +0.05
            self.factor_score = min(2.5, self.factor_score + 0.05)
        elif return_pct > -3:   # 小幅亏损 -0.1
            self.factor_score = max(0.3, self.factor_score - 0.1)
        else:                   # 大幅亏损 -0.2
            self.factor_score = max(0.3, self.factor_score - 0.2)
        
        # 更新可靠性
        self.reliability = self.win_rate * (1 - abs(self.avg_return) / 20)  # 收益稳定性调整
        
        self.signal_history.append({
            "return_pct": return_pct,
            "factor_score": self.factor_score,
            "timestamp": datetime.now().isoformat()
        })


class FactorScoringSystem:
    """
    技术指标因子评分系统
    不再给"逻辑描述"打分，而是给"技术指标因子"打分
    """
    
    def __init__(self, data_dir: str = "wyckoff_quant/factor_scores"):
        self.data_dir = data_dir
        self.factor_scores: Dict[str, FactorPerformance] = {}
        os.makedirs(data_dir, exist_ok=True)
        self._load_data()
    
    def _load_data(self):
        """加载因子评分数据"""
        file_path = os.path.join(self.data_dir, "factor_performances.json")
        if os.path.exists(file_path):
            with open(file_path, 'r') as f:
                data = json.load(f)
                for key, value in data.items():
                    self.factor_scores[key] = FactorPerformance(**value)
    
    def _save_data(self):
        """保存因子评分数据"""
        file_path = os.path.join(self.data_dir, "factor_performances.json")
        data = {}
        for k, v in self.factor_scores.items():
            d = asdict(v)
            # 转换枚举为字符串
            d['factor_type'] = v.factor_type.value
            data[k] = d
        with open(file_path, 'w') as f:
            json.dump(data, f, indent=2)
    
    def get_factor_key(self, factor_type: TechnicalFactorType, params: Dict) -> str:
        """生成因子唯一标识"""
        # 如 "MA_CROSS_ma5_ma10" 或 "RSI_threshold_50"
        param_str = "_".join([f"{k}{v}" for k, v in sorted(params.items())])
        return f"{factor_type.value}_{param_str}"
    
    def record_signal(self, factor: TechnicalFactor, return_pct: float):
        """记录因子信号及结果"""
        factor_key = self.get_factor_key(factor.factor_type, factor.params)
        
        if factor_key not in self.factor_scores:
            self.factor_scores[factor_key] = FactorPerformance(
                factor_type=factor.factor_type,
                factor_params=factor.params
            )
        
        self.factor_scores[factor_key].update_performance(return_pct)
        self._save_data()
        
        logger.info(f"因子 {factor.factor_name} 信号记录: 收益{return_pct:+.2f}%, "
                   f"当前评分 {self.factor_scores[factor_key].factor_score:.2f}, "
                   f"胜率 {self.factor_scores[factor_key].win_rate:.1%}")
    
    def get_factor_weight(self, factor: TechnicalFactor) -> float:
        """获取因子权重（用于选股时加权）"""
        factor_key = self.get_factor_key(factor.factor_type, factor.params)
        if factor_key in self.factor_scores:
            return self.factor_scores[factor_key].factor_score
        return 1.0  # 默认权重
    
    def calculate_stock_score(self, factors: List[TechnicalFactor]) -> float:
        """
        根据个股触发的技术指标因子计算综合分数
        使用因子评分加权
        """
        if not factors:
            return 0.0
        
        total_score = 0.0
        total_weight = 0.0
        
        for factor in factors:
            weight = self.get_factor_weight(factor)
            # 因子分数 = 触发强度 × 权重 × 置信度
            factor_score = factor.value * weight * factor.confidence
            total_score += factor_score
            total_weight += weight * factor.confidence
        
        return total_score / total_weight if total_weight > 0 else 0.0
    
    def generate_factor_report(self) -> str:
        """生成因子绩效报告"""
        lines = [
            "=" * 70,
            "技术指标因子绩效报告",
            f"生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
            "=" * 70,
            "",
            "【因子排名（按评分）】",
            "-" * 70,
            f"{'排名':<4} {'因子名称':<25} {'信号数':<8} {'胜率':<8} {'均收益':<8} {'评分':<6}",
            "-" * 70,
        ]
        
        sorted_factors = sorted(
            self.factor_scores.items(),
            key=lambda x: x[1].factor_score,
            reverse=True
        )
        
        for i, (key, perf) in enumerate(sorted_factors[:20], 1):
            factor_name = perf.factor_type.value
            lines.append(
                f"{i:<4} {factor_name:<25} {perf.total_signals:<8} "
                f"{perf.win_rate:<8.1%} {perf.avg_return:<8.2f}% {perf.factor_score:<6.2f}"
            )
        
        lines.append("=" * 70)
        return "\n".join(lines)


# ==================== 4. 自我迭代工作流（参考SIRIUS + R&D-Agent） ====================

class SelfImprovementWorkflow:
    """
    自我迭代工作流
    参考：
    - SIRIUS: 轨迹评估 → 成功模式学习 → 失败反馈再生 → 迭代优化
    - R&D-Agent(Q): Research → Development → Feedback → 迭代
    """
    
    def __init__(self, factor_system: FactorScoringSystem, leader_system: LeaderIdentificationSystem):
        self.factor_system = factor_system
        self.leader_system = leader_system
        self.iteration_count = 0
        self.improvement_log = []
    
    def iteration_cycle(self, recent_selections: List[Dict]):
        """
        单次迭代周期
        
        Args:
            recent_selections: 近期选股记录，包含：
                - stock_code, stock_name
                - selected_factors: List[TechnicalFactor] 选股时触发的因子
                - t20_return: T+20实际收益
        """
        print(f"\n{'='*70}")
        print(f"自我迭代周期 #{self.iteration_count + 1}")
        print(f"{'='*70}")
        
        # ===== Phase 1: 轨迹评估（Trajectory Evaluation）=====
        print("\n【Phase 1】轨迹评估 - 分析近期选股表现...")
        successful_patterns = []  # 成功模式
        failed_patterns = []      # 失败模式
        
        for selection in recent_selections:
            code = selection['stock_code']
            return_pct = selection.get('t20_return', 0)
            factors = selection.get('selected_factors', [])
            
            # 记录每个因子的表现
            for factor in factors:
                self.factor_system.record_signal(factor, return_pct)
            
            # 分类成功/失败模式
            if return_pct > 2:  # 成功
                successful_patterns.append({
                    'code': code,
                    'return': return_pct,
                    'factors': [f.factor_type.value for f in factors]
                })
            elif return_pct < -3:  # 失败
                failed_patterns.append({
                    'code': code,
                    'return': return_pct,
                    'factors': [f.factor_type.value for f in factors]
                })
        
        print(f"  成功模式: {len(successful_patterns)} 个")
        print(f"  失败模式: {len(failed_patterns)} 个")
        
        # ===== Phase 2: 模式学习（Pattern Learning）=====
        print("\n【Phase 2】模式学习 - 提取高胜率因子组合...")
        
        # 分析成功模式中的共同因子
        success_factor_counts = {}
        for pattern in successful_patterns:
            for factor_name in pattern['factors']:
                success_factor_counts[factor_name] = success_factor_counts.get(factor_name, 0) + 1
        
        # 分析失败模式中的共同因子（需要避免）
        failure_factor_counts = {}
        for pattern in failed_patterns:
            for factor_name in pattern['factors']:
                failure_factor_counts[factor_name] = failure_factor_counts.get(factor_name, 0) + 1
        
        print("  高胜率因子:")
        for factor, count in sorted(success_factor_counts.items(), key=lambda x: x[1], reverse=True)[:5]:
            print(f"    - {factor}: {count}次")
        
        print("  高风险因子:")
        for factor, count in sorted(failure_factor_counts.items(), key=lambda x: x[1], reverse=True)[:5]:
            print(f"    - {factor}: {count}次")
        
        # ===== Phase 3: 反馈再生（Feedback & Regeneration）=====
        print("\n【Phase 3】反馈再生 - 调整因子权重和参数...")
        
        improvements = []
        
        # 根据表现调整因子参数
        for factor_key, perf in self.factor_system.factor_scores.items():
            old_score = perf.factor_score
            
            # 如果胜率高且平均收益好，提高权重
            if perf.win_rate > 0.6 and perf.avg_return > 3:
                if perf.factor_score < 2.0:
                    perf.factor_score = min(2.5, perf.factor_score * 1.1)
                    improvements.append(f"提升 {factor_key} 权重: {old_score:.2f} → {perf.factor_score:.2f}")
            
            # 如果胜率低，降低权重
            elif perf.win_rate < 0.4 and perf.total_signals > 5:
                if perf.factor_score > 0.5:
                    perf.factor_score = max(0.3, perf.factor_score * 0.9)
                    improvements.append(f"降低 {factor_key} 权重: {old_score:.2f} → {perf.factor_score:.2f}")
        
        if improvements:
            print("  调整详情:")
            for imp in improvements[:10]:  # 只显示前10条
                print(f"    {imp}")
        else:
            print("  暂无需要调整的因子")
        
        # ===== Phase 4: 迭代总结 =====
        self.iteration_count += 1
        self.improvement_log.append({
            'iteration': self.iteration_count,
            'timestamp': datetime.now().isoformat(),
            'success_patterns': len(successful_patterns),
            'failure_patterns': len(failed_patterns),
            'improvements': improvements
        })
        
        print(f"\n{'='*70}")
        print(f"迭代 #{self.iteration_count} 完成")
        print(f"{'='*70}")


# ==================== 使用示例 ====================

if __name__ == "__main__":
    print("=" * 70)
    print("技术指标因子评分与龙头识别系统 v2.0")
    print("=" * 70)
    
    # 初始化系统
    factor_system = FactorScoringSystem()
    leader_system = LeaderIdentificationSystem()
    workflow = SelfImprovementWorkflow(factor_system, leader_system)
    
    # 示例1：识别板块龙头
    print("\n【示例1】识别CPO板块龙头")
    print("-" * 70)
    
    # 模拟CPO板块股票数据
    cpo_stocks = [
        {
            "code": "000988", "name": "华工科技",
            "close": 116.08, "ma5": 112.5, "ma10": 110.2, "ma20": 108.0, "ma60": 105.5,
            "high_20": 115.0, "volume": 500000, "volume_ma5": 350000,
            "main_inflow": 2500, "turnover": 8.5,
            "period_return": 12.5  # 近5日涨幅
        },
        {
            "code": "300502", "name": "新易盛",
            "close": 98.5, "ma5": 95.0, "ma10": 93.2, "ma20": 91.5, "ma60": 89.0,
            "high_20": 96.0, "volume": 450000, "volume_ma5": 320000,
            "main_inflow": 1800, "turnover": 7.2,
            "period_return": 8.3
        },
        {
            "code": "300394", "name": "天孚通信",
            "close": 85.2, "ma5": 84.0, "ma10": 84.5, "ma20": 85.0, "ma60": 86.0,  # 均线走平
            "high_20": 88.0, "volume": 200000, "volume_ma5": 280000,  # 缩量
            "main_inflow": -500, "turnover": 4.5,  # 资金流出
            "period_return": 2.1
        },
    ]
    
    leaders = leader_system.identify_leaders("CPO", cpo_stocks)
    
    print(f"\n板块龙头排名：")
    for leader in leaders:
        status = "👑 龙头" if leader.is_leader else ""
        print(f"\n{leader.leader_rank}. {leader.stock_name}({leader.stock_code}) {status}")
        print(f"   龙头分: {leader.leader_score:.1f}")
        print(f"   趋势强度: {leader.trend_strength:.1f} | 资金强度: {leader.capital_strength:.1f} | 人气强度: {leader.popularity_strength:.1f}")
        print(f"   触发因子: {', '.join([f.factor_name for f in leader.triggered_factors])}")
    
    # 示例2：自我迭代
    print("\n\n【示例2】自我迭代工作流")
    print("-" * 70)
    
    # 模拟近期选股记录
    recent_selections = [
        {
            "stock_code": "000988",
            "selected_factors": [
                TechnicalFactor(TechnicalFactorType.TREND_MA_CROSS, "MA多头排列", 1.0, True, 0.9, {}),
                TechnicalFactor(TechnicalFactorType.VOLUME_EXPANSION, "放量", 1.8, True, 0.85, {}),
                TechnicalFactor(TechnicalFactorType.LEADER_SECTOR_RS, "板块相对强度", 1.3, True, 0.9, {}),
            ],
            "t20_return": 11.5  # 大涨
        },
        {
            "stock_code": "300394",
            "selected_factors": [
                TechnicalFactor(TechnicalFactorType.TREND_MA_SUPPORT, "均线支撑", 1.0, True, 0.6, {}),
                TechnicalFactor(TechnicalFactorType.VOLUME_CONTRACT, "缩量", 0.7, True, 0.5, {}),
            ],
            "t20_return": -5.2  # 亏损
        },
    ]
    
    workflow.iteration_cycle(recent_selections)
    
    # 示例3：查看因子报告
    print("\n\n【示例3】因子绩效报告")
    print("-" * 70)
    print(factor_system.generate_factor_report())
