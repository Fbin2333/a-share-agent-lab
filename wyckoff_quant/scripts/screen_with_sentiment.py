"""
Wyckoff Quant - 融合新闻情绪的选股流程
选股 = 技术面(60%) + 情绪面(40%)
"""

from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from typing import List, Dict
from wyckoff_quant.core.news_sentiment_analyzer import ScreeningWithSentiment


def screen_with_news_sentiment(candidates: List[Dict]) -> List[Dict]:
    """
    融合新闻情绪的选股流程
    
    Args:
        candidates: 候选股票列表，每项需包含:
            - code: 股票代码
            - name: 股票名称
            - technical_score: 技术面评分(0-100)
            - selection_logic: 选股逻辑说明
    
    Returns:
        增加sentiment分析的综合评分结果
    """
    print("=" * 70)
    print("Wyckoff Quant - 融合新闻情绪的选股")
    print("=" * 70)
    print(f"\n候选股票数量: {len(candidates)}")
    print("评分权重: 技术面60% + 情绪面40%")
    print()
    
    screener = ScreeningWithSentiment()
    results = screener.screen_with_sentiment(candidates)
    
    # 打印结果
    print("\n" + "=" * 70)
    print("选股结果（按综合分数排序）")
    print("=" * 70)
    
    for i, stock in enumerate(results[:10], 1):  # 显示前10
        print(f"\n【{i}】{stock['code']} {stock['name']}")
        print(f"  技术面: {stock.get('technical_score', 0):.1f}/100")
        print(f"  情绪面: {stock['sentiment_normalized']:.1f}/100 (原始{stock['sentiment_score']:+.2f})")
        print(f"  综合分: {stock['total_score']:.1f}/100")
        print(f"  选股逻辑: {stock.get('selection_logic', 'N/A')}")
    
    return results


def main():
    """测试融合新闻情绪的选股"""
    
    # 模拟候选股票（实际应从选股器获取）
    candidates = [
        {
            "code": "000988",
            "name": "华工科技",
            "technical_score": 85,
            "selection_logic": "CPO龙头，Spring形态，量价突破"
        },
        {
            "code": "300502",
            "name": "新易盛",
            "technical_score": 80,
            "selection_logic": "光模块，量价配合，趋势向上"
        },
        {
            "code": "002875",
            "name": "安奈儿",
            "technical_score": 60,
            "selection_logic": "洗盘后震荡，等待翻红"
        },
        {
            "code": "002173",
            "name": "创新医疗",
            "technical_score": 45,
            "selection_logic": "破位，需止损"
        },
        {
            "code": "000001",
            "name": "平安银行",
            "technical_score": 70,
            "selection_logic": "银行龙头，MA多头，防御性好"
        },
    ]
    
    results = screen_with_news_sentiment(candidates)
    
    # 输出JSON格式供后续使用
    print("\n" + "=" * 70)
    print("JSON格式输出（供程序调用）")
    print("=" * 70)
    import json
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
