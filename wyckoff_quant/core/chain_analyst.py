from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping


DEFAULT_CHAIN_LIBRARY: dict[str, dict[str, Any]] = {
    "energy_storage": {
        "chain_id": "energy_storage",
        "chain_name": "储能",
        "keywords": ["储能", "大储", "工商储", "储能订单", "电芯", "六氟磷酸锂"],
        "nodes": [
            {
                "node_id": "system_integrator",
                "label": "储能系统集成商",
                "industry_code": "BK1052",
                "margin_range": "8%-15%",
                "substitutability": "high",
                "scarcity": "medium",
                "cross_domain_pull": [],
                "pricing_power_score": 0.36,
                "ths_tags": ["储能", "电力设备"],
                "stock_codes": ["300274", "300827"],
                "reason": "订单表面最热，但竞争者众多，利润容易被压缩。",
            },
            {
                "node_id": "battery_cell",
                "label": "储能电芯厂",
                "industry_code": "BK1036",
                "margin_range": "5%-12%",
                "substitutability": "high",
                "scarcity": "medium",
                "cross_domain_pull": ["动力电池"],
                "pricing_power_score": 0.42,
                "ths_tags": ["锂电池"],
                "stock_codes": ["300750", "002460"],
                "reason": "制造端扩产快，议价权通常弱于关键辅材。",
            },
            {
                "node_id": "fluorochemical_materials",
                "label": "六氟磷酸锂/氟化工辅材",
                "industry_code": "BK0475",
                "margin_range": "25%-35%",
                "substitutability": "low",
                "scarcity": "high",
                "cross_domain_pull": ["动力电池", "消费电子"],
                "pricing_power_score": 0.86,
                "ths_tags": ["氟化工", "电解液"],
                "stock_codes": ["002407", "002709", "603379"],
                "reason": "关键辅材供给弹性差，且被多个下游同时争抢，最容易卡住利润。",
            },
        ],
    },
    "photovoltaic": {
        "chain_id": "photovoltaic",
        "chain_name": "光伏",
        "keywords": ["光伏", "组件", "逆变器", "电站", "银浆", "石英砂"],
        "nodes": [
            {
                "node_id": "module",
                "label": "组件厂",
                "industry_code": "BK1045",
                "margin_range": "6%-12%",
                "substitutability": "high",
                "scarcity": "medium",
                "cross_domain_pull": [],
                "pricing_power_score": 0.34,
                "ths_tags": ["光伏组件"],
                "stock_codes": ["601012", "600438"],
                "reason": "整机端价格战频繁，利润承压明显。",
            },
            {
                "node_id": "silver_paste",
                "label": "银浆/导电材料",
                "industry_code": "BK0538",
                "margin_range": "20%-30%",
                "substitutability": "low",
                "scarcity": "high",
                "cross_domain_pull": ["半导体封装"],
                "pricing_power_score": 0.79,
                "ths_tags": ["电子化学品", "光伏辅材"],
                "stock_codes": ["300655", "300236"],
                "reason": "高效电池路线升级会先抬升高端辅材议价权。",
            },
            {
                "node_id": "high_purity_quartz",
                "label": "高纯石英砂",
                "industry_code": "BK0538",
                "margin_range": "30%-45%",
                "substitutability": "low",
                "scarcity": "high",
                "cross_domain_pull": ["半导体石英"],
                "pricing_power_score": 0.83,
                "ths_tags": ["非金属材料"],
                "stock_codes": ["603688", "605286"],
                "reason": "高纯材料供给稀缺，且质量门槛高，典型强议价节点。",
            },
        ],
    },
    "ai_computing": {
        "chain_id": "ai_computing",
        "chain_name": "AI算力",
        "keywords": ["AI算力", "算力", "服务器", "AIDC", "GPU", "HBM", "光模块"],
        "nodes": [
            {
                "node_id": "server_assembler",
                "label": "AI服务器整机",
                "industry_code": "BK1041",
                "margin_range": "8%-15%",
                "substitutability": "medium",
                "scarcity": "medium",
                "cross_domain_pull": [],
                "pricing_power_score": 0.4,
                "ths_tags": ["服务器"],
                "stock_codes": ["000977", "603019"],
                "reason": "整机订单看起来热，但利润更多被上游关键器件拿走。",
            },
            {
                "node_id": "optical_module",
                "label": "高速光模块",
                "industry_code": "BK0737",
                "margin_range": "20%-35%",
                "substitutability": "medium",
                "scarcity": "high",
                "cross_domain_pull": ["数据中心互联"],
                "pricing_power_score": 0.78,
                "ths_tags": ["CPO", "光通信"],
                "stock_codes": ["300308", "300502", "603083"],
                "reason": "带宽升级越快，光模块越容易成为阶段性卡点。",
            },
            {
                "node_id": "hbm_packaging",
                "label": "HBM/先进封装材料",
                "industry_code": "BK1032",
                "margin_range": "25%-40%",
                "substitutability": "low",
                "scarcity": "high",
                "cross_domain_pull": ["高端存储", "先进制程"],
                "pricing_power_score": 0.84,
                "ths_tags": ["先进封装", "半导体材料"],
                "stock_codes": ["002409", "688300"],
                "reason": "先进封装和高带宽存储的瓶颈环节更容易形成强议价权。",
            },
        ],
    },
    "robotics": {
        "chain_id": "robotics",
        "chain_name": "机器人",
        "keywords": ["机器人", "人形机器人", "减速器", "伺服", "丝杠", "执行器"],
        "nodes": [
            {
                "node_id": "robot_assembler",
                "label": "机器人整机",
                "industry_code": "BK0906",
                "margin_range": "10%-18%",
                "substitutability": "medium",
                "scarcity": "medium",
                "cross_domain_pull": [],
                "pricing_power_score": 0.38,
                "ths_tags": ["机器人"],
                "stock_codes": ["300024", "688165"],
                "reason": "整机故事最热，但利润常被核心零部件分走。",
            },
            {
                "node_id": "harmonic_reducer",
                "label": "谐波减速器/精密传动",
                "industry_code": "BK1040",
                "margin_range": "25%-40%",
                "substitutability": "low",
                "scarcity": "high",
                "cross_domain_pull": ["工业自动化"],
                "pricing_power_score": 0.82,
                "ths_tags": ["减速器", "精密传动"],
                "stock_codes": ["300124", "688017"],
                "reason": "精密传动难度高、验证周期长，是机器人链的典型强议价节点。",
            },
            {
                "node_id": "ball_screw",
                "label": "滚柱丝杠/线性执行部件",
                "industry_code": "BK1040",
                "margin_range": "20%-35%",
                "substitutability": "low",
                "scarcity": "high",
                "cross_domain_pull": ["数控机床", "汽车电动化"],
                "pricing_power_score": 0.8,
                "ths_tags": ["丝杠", "高端装备"],
                "stock_codes": ["300718", "688017"],
                "reason": "多领域争抢高精度丝杠，会持续抬升议价权。",
            },
        ],
    },
    "semiconductor_equipment": {
        "chain_id": "semiconductor_equipment",
        "chain_name": "半导体设备",
        "keywords": ["半导体设备", "晶圆厂", "扩产", "刻蚀", "CMP", "零部件"],
        "nodes": [
            {
                "node_id": "equipment_integrator",
                "label": "设备整机厂",
                "industry_code": "BK1032",
                "margin_range": "18%-30%",
                "substitutability": "medium",
                "scarcity": "high",
                "cross_domain_pull": [],
                "pricing_power_score": 0.68,
                "ths_tags": ["半导体设备"],
                "stock_codes": ["300604", "688012"],
                "reason": "整机本身已较强，但高端零部件和耗材有时更卡脖子。",
            },
            {
                "node_id": "precision_parts",
                "label": "真空腔体/精密零部件",
                "industry_code": "BK1032",
                "margin_range": "22%-35%",
                "substitutability": "low",
                "scarcity": "high",
                "cross_domain_pull": ["泛半导体设备"],
                "pricing_power_score": 0.81,
                "ths_tags": ["半导体零部件"],
                "stock_codes": ["688630", "688106"],
                "reason": "验证门槛高、客户切换慢，零部件更容易形成稳定议价权。",
            },
            {
                "node_id": "cmp_materials",
                "label": "CMP耗材/高纯材料",
                "industry_code": "BK1032",
                "margin_range": "25%-40%",
                "substitutability": "low",
                "scarcity": "high",
                "cross_domain_pull": ["先进制程"],
                "pricing_power_score": 0.83,
                "ths_tags": ["半导体材料"],
                "stock_codes": ["300655", "688019"],
                "reason": "高纯耗材重复采购、认证周期长，是利润更稳的节点。",
            },
        ],
    },
    "brain_computer_interface": {
        "chain_id": "brain_computer_interface",
        "chain_name": "脑机接口",
        "keywords": ["脑机", "脑机接口", "BCI", "脑电", "神经接口", "意念控制"],
        "nodes": [
            {
                "node_id": "brain_signal_acquisition",
                "label": "脑电采集/信号处理",
                "industry_code": "BK1513",
                "margin_range": "20%-38%",
                "substitutability": "low",
                "scarcity": "medium",
                "cross_domain_pull": ["康复医疗", "智能硬件"],
                "pricing_power_score": 0.76,
                "ths_tags": ["脑机接口", "脑电设备"],
                "stock_codes": ["688626", "300007"],
                "reason": "从主题演化路径看，真正先受益的通常不是泛概念整机，而是脑电采集与信号处理等关键接口环节。",
            }
        ],
    },
}


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        if value in ("", None):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _dedup_strings(values: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for value in values:
        text = str(value or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        ordered.append(text)
    return ordered


@dataclass
class ChainAnalysis:
    narrative: str
    chain_id: str
    chain_name: str
    matched_keywords: list[str]
    top_node: dict[str, Any]
    related_codes: list[str]
    confidence: float
    reason: str
    missing_data_types: list[str] = field(default_factory=list)
    library_source: str = "official"
    experimental: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


CHAIN_CANDIDATE_SEEDS: dict[str, dict[str, Any]] = {
    "low_altitude": {
        "chain_name": "低空经济",
        "keywords": ["低空经济", "低空", "eVTOL", "无人机", "通航"],
        "hypothesis": "低空产业催化升温时，核心飞控、复材和空域基础设施更可能形成阶段性议价权。",
        "nodes": [
            {
                "node_id": "flight_control_and_sensors",
                "label": "飞控/机载感知",
                "industry_code": "BK1040",
                "margin_range": "18%-32%",
                "substitutability": "low",
                "scarcity": "medium",
                "cross_domain_pull": ["军工电子"],
                "pricing_power_score": 0.72,
                "ths_tags": ["无人机", "军工电子"],
                "stock_codes": ["300696", "300719"],
                "reason": "控制与感知环节验证门槛高，往往比整机更容易形成利润集中。",
            }
        ],
    },
    "solid_state_battery": {
        "chain_name": "固态电池",
        "keywords": ["固态电池", "半固态", "固态电解质", "硫化物电解质"],
        "hypothesis": "固态电池主题发酵时，电解质和关键材料比整包环节更可能成为强议价节点。",
        "nodes": [
            {
                "node_id": "solid_electrolyte_material",
                "label": "固态电解质材料",
                "industry_code": "BK0475",
                "margin_range": "22%-38%",
                "substitutability": "low",
                "scarcity": "high",
                "cross_domain_pull": ["动力电池"],
                "pricing_power_score": 0.78,
                "ths_tags": ["固态电池", "锂电材料"],
                "stock_codes": ["300037", "688116"],
                "reason": "新路线真正卡脖子的通常是材料体系与工艺兼容性。",
            }
        ],
    },
    "copper_interconnect": {
        "chain_name": "铜缆高速连接",
        "keywords": ["铜缆", "高速连接", "AEC", "DAC", "高速铜连接"],
        "hypothesis": "算力互联升级时，高速铜连接与连接器链有机会成为新的盈利集中点。",
        "nodes": [
            {
                "node_id": "high_speed_connector",
                "label": "高速连接器/铜连接",
                "industry_code": "BK0737",
                "margin_range": "18%-30%",
                "substitutability": "medium",
                "scarcity": "medium",
                "cross_domain_pull": ["数据中心互联"],
                "pricing_power_score": 0.74,
                "ths_tags": ["连接器", "高速铜缆"],
                "stock_codes": ["300570", "002463"],
                "reason": "短距高速互联切换时，连接器与线缆方案会直接受益。",
            }
        ],
    },
}


class ChainAnalyst:
    def __init__(self, runtime_root: str | Path) -> None:
        self.runtime_root = Path(runtime_root)
        self.skills_root = self.runtime_root / "chain_skills"
        self.chains_root = self.skills_root / "chains"
        self.candidate_root = self.skills_root / "candidate_chains"
        self.observation_root = self.skills_root / "observation_log"
        self.confirmed_root = self.skills_root / "confirmed_patterns"
        self.rejected_root = self.skills_root / "rejected_patterns"
        self._ensure_layout()

    def _ensure_layout(self) -> None:
        self.chains_root.mkdir(parents=True, exist_ok=True)
        self.candidate_root.mkdir(parents=True, exist_ok=True)
        self.observation_root.mkdir(parents=True, exist_ok=True)
        self.confirmed_root.mkdir(parents=True, exist_ok=True)
        self.rejected_root.mkdir(parents=True, exist_ok=True)
        for chain_id, payload in DEFAULT_CHAIN_LIBRARY.items():
            path = self.chains_root / f"{chain_id}.json"
            if not path.exists():
                path.write_text(
                    json.dumps(payload, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )

    def load_chain_library(self, include_candidate: bool = True) -> dict[str, dict[str, Any]]:
        library: dict[str, dict[str, Any]] = {}
        roots = [self.chains_root]
        if include_candidate:
            roots.append(self.candidate_root)
        for root in roots:
            source = "candidate" if root == self.candidate_root else "official"
            for path in sorted(root.glob("*.json")):
                try:
                    payload = json.loads(path.read_text(encoding="utf-8"))
                except Exception:
                    continue
                chain_id = str(payload.get("chain_id") or path.stem).strip()
                if not chain_id:
                    continue
                item = dict(payload)
                item.setdefault("library_source", source)
                item.setdefault("experimental", source == "candidate")
                library[chain_id] = item
        if not library:
            return {
                key: {**dict(value), "library_source": "official", "experimental": False}
                for key, value in DEFAULT_CHAIN_LIBRARY.items()
            }
        return library

    def extract_narratives(self, texts: Iterable[str]) -> list[str]:
        library = self.load_chain_library()
        hits: list[tuple[int, str]] = []
        for text in texts:
            normalized = str(text or "").strip()
            if not normalized:
                continue
            for chain in library.values():
                keywords = [str(item) for item in chain.get("keywords", []) or []]
                matched = [item for item in keywords if item and item in normalized]
                if matched:
                    hits.append((len(matched), normalized))
                    break
        hits.sort(key=lambda item: (-item[0], item[1]))
        return _dedup_strings(item[1] for item in hits[:5])

    def analyze_narrative(self, narrative: str) -> ChainAnalysis:
        normalized = str(narrative or "").strip()
        if not normalized:
            raise ValueError("narrative 不能为空")

        library = self.load_chain_library()
        best_chain: dict[str, Any] | None = None
        best_keywords: list[str] = []
        for chain in library.values():
            keywords = [str(item) for item in chain.get("keywords", []) or []]
            matched = [item for item in keywords if item and item in normalized]
            if len(matched) > len(best_keywords):
                best_chain = chain
                best_keywords = matched

        if best_chain is None:
            raise ValueError(f"未识别到可分析产业链: {normalized}")

        nodes = [dict(item) for item in best_chain.get("nodes", []) or []]
        if not nodes:
            raise ValueError(f"产业链知识库缺少节点: {best_chain.get('chain_id')}")
        top_node = max(nodes, key=lambda item: _safe_float(item.get("pricing_power_score")))
        related_codes = _dedup_strings(top_node.get("stock_codes", []) or [])
        cross_domain_pull = _dedup_strings(top_node.get("cross_domain_pull", []) or [])

        confidence = 0.45
        confidence += min(len(best_keywords), 3) * 0.12
        confidence += _safe_float(top_node.get("pricing_power_score")) * 0.25
        if cross_domain_pull:
            confidence += 0.05
        confidence = max(0.2, min(0.96, round(confidence, 4)))

        missing_data_types: list[str] = []
        if len(best_keywords) <= 1:
            missing_data_types.append("ths_concept_list")
        if not related_codes:
            missing_data_types.append("ths_industry_stock_list")
        if _safe_float(top_node.get("pricing_power_score")) < 0.75:
            missing_data_types.append("company_gross_margin")

        reason_parts = [
            f"叙事命中关键词: {', '.join(best_keywords)}" if best_keywords else "叙事命中弱，需补充上下文",
            f"最强节点: {top_node.get('label')}",
            f"毛利率区间 {top_node.get('margin_range')}",
            f"可替代性 {top_node.get('substitutability')}",
            f"稀缺性 {top_node.get('scarcity')}",
        ]
        if cross_domain_pull:
            reason_parts.append(f"跨行业争抢: {', '.join(cross_domain_pull)}")
        if top_node.get("reason"):
            reason_parts.append(str(top_node.get("reason")))

        return ChainAnalysis(
            narrative=normalized,
            chain_id=str(best_chain.get("chain_id") or ""),
            chain_name=str(best_chain.get("chain_name") or best_chain.get("chain_id") or ""),
            matched_keywords=best_keywords,
            top_node=top_node,
            related_codes=related_codes,
            confidence=confidence,
            reason="；".join(reason_parts),
            missing_data_types=_dedup_strings(missing_data_types),
            library_source=str(best_chain.get("library_source") or "official"),
            experimental=bool(best_chain.get("experimental")),
        )

    def update_candidate_chains_from_texts(self, texts: Iterable[str]) -> list[dict[str, Any]]:
        normalized_texts = [str(text or "").strip() for text in texts if str(text or "").strip()]
        if not normalized_texts:
            return []
        library = self.load_chain_library(include_candidate=True)
        created: list[dict[str, Any]] = []
        for chain_id, seed in CHAIN_CANDIDATE_SEEDS.items():
            if chain_id in library:
                continue
            keywords = [str(item) for item in seed.get("keywords", []) or []]
            matched_texts = [text for text in normalized_texts if any(keyword and keyword in text for keyword in keywords)]
            if len(matched_texts) < 2:
                continue
            payload = {
                "chain_id": chain_id,
                "chain_name": str(seed.get("chain_name") or chain_id),
                "keywords": keywords,
                "nodes": [dict(item) for item in seed.get("nodes", []) or []],
                "status": "candidate",
                "signal_count": len(matched_texts),
                "origin_news": matched_texts[:5],
                "hypothesis": str(seed.get("hypothesis") or ""),
                "library_source": "candidate",
                "experimental": True,
                "proposed_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            }
            path = self.candidate_root / f"{chain_id}.json"
            path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            self.append_observation(
                chain_id=chain_id,
                event="candidate_created",
                payload={
                    "chain_name": payload["chain_name"],
                    "signal_count": payload["signal_count"],
                    "library_source": "candidate",
                },
            )
            created.append(payload)
        return created

    def append_observation(self, chain_id: str, *, event: str, payload: Mapping[str, Any]) -> Path:
        path = self.observation_root / f"{chain_id}.jsonl"
        record = {
            "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
            "event": event,
            **dict(payload),
        }
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        return path

    def record_pattern(
        self,
        *,
        trade_date: str,
        analysis: Mapping[str, Any],
        outcome: str,
        note: str,
    ) -> Path:
        root = self.confirmed_root if outcome == "confirmed" else self.rejected_root
        root.mkdir(parents=True, exist_ok=True)
        slug = str(analysis.get("chain_id") or "unknown")
        path = root / f"{trade_date}-{slug}.json"
        payload = {
            "trade_date": trade_date,
            "outcome": outcome,
            "note": note,
            "analysis": dict(analysis),
        }
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return path
