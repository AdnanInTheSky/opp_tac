"""Individual vs Firm tagging, and the relevance filter.

bidder_type() answers "who can apply": "individual" (one consultant), "firm" (company, NGO,
consortium, supplier) or "unknown". Order of evidence, strongest first:
  1. the source's own procurement method / notice type (e-GP "IC", World Bank "Individual
     Consultant Selection", UNDP "IC - Individual contractor", UNGM "Call for individual consultants")
  2. the title
  3. the first part of the description
When signals disagree or there are none it says "unknown" rather than guess: a wrong tag is
worse than no tag.
"""
from __future__ import annotations

import re
from typing import Optional

INDIVIDUAL, FIRM, UNKNOWN = "individual", "firm", "unknown"

METHOD_INDIVIDUAL = re.compile(
    r"\b(individual\s+consultant(s|\s+selection)?|individual\s+contractor|call\s+for\s+individual\s+consultants?|"
    r"ics|ic|ic\s*-\s*individual)\b", re.I)
METHOD_FIRM = re.compile(
    r"\b(qcbs|qbs|fbs|lcs|cqs|sfb|sbcq|sss|cso|otm|ltm|tstm|ostetm|rfq[ul]?|itb|ifb|rfb|"
    r"quality\s+and\s+cost[- ]based|quality\s+based|fixed\s+budget|least\s+cost|consultant\s+qualification|"
    r"request\s+for\s+(bids|quotations?|proposals?)|invitation\s+(for|to)\s+bids?|rfp|"
    r"call\s+for\s+implementing\s+partners)\b", re.I)

TITLE_INDIVIDUAL = re.compile(
    r"\b(individual\s+(consultant|consultancy|contractor|expert|specialist)s?|"
    r"(national|international|local|short[- ]term|long[- ]term|independent)\s+(consultant|expert|specialist|adviser|advisor)s?|"
    r"(hiring|recruitment|selection|engagement|appointment)\s+of\s+(an?\s+)?(individual\s+|national\s+|international\s+)?"
    r"(consultant|expert|specialist|adviser|advisor)|"
    r"ic\b|consultant\s*\(individual\)|freelance|roster\s+of\s+(consultants|experts))", re.I)
TITLE_FIRM = re.compile(
    r"\b(firms?|company|companies|consortium|joint\s+venture|consulting\s+firm|consultancy\s+firm|"
    r"organi[sz]ations?|ngos?|institutions?|suppliers?|vendors?|bidders?|(?<!individual\s)contractors?|service\s+providers?|"
    r"agency|agencies|implementing\s+partners?)\b", re.I)
# a bare job title ("Gender and Social Specialist", "Training Specialist", "Estimator")
JOB_TITLE = re.compile(r"\b(consultant|specialist|expert|adviser|advisor|estimator|engineer|officer|coordinator|"
                       r"analyst|trainer|facilitator|researcher|enumerator|economist|editor|translator)s?\s*$", re.I)

GOODS_WORKS = re.compile(
    r"\b(supply|supplies|procurement\s+of\s+(goods|equipment|vehicles?)|purchase\s+of|delivery\s+of|construction|"
    r"civil\s+works?|works?\s+for|rehabilitation\s+of|repair|maintenance|renovation|installation|furniture|"
    r"vehicles?|printing|stationery|catering|cleaning|security\s+(guard|services)|fuel|toner|printers?|"
    r"computers?|laptops?|equipment|machinery|spare\s+parts|medicines?|road|bridge|building|drain|culvert|"
    r"embankment|tube\s*wells?|solar|generator)\b", re.I)
CONSULTING = re.compile(
    r"\b(consult\w*|study|studies|survey|assessment|evaluation|research|review|analysis|baseline|endline|"
    r"technical\s+assistance|capacity\s+building|training|advisory|design|supervision|feasibility|"
    r"terms\s+of\s+reference|tor|expressions?\s+of\s+interest|eoi|expert|specialist|adviser|advisor|audit|"
    r"monitoring|mapping|strategy|policy|documentation|facilitat\w*|develop\w*|software|digiti[sz]\w*)\b", re.I)


def bidder_type(title: str, detail: str = "", method: str = "") -> str:
    m_ind, m_firm = bool(METHOD_INDIVIDUAL.search(method or "")), bool(METHOD_FIRM.search(method or ""))
    if m_ind != m_firm:
        return INDIVIDUAL if m_ind else FIRM
    t_ind, t_firm = bool(TITLE_INDIVIDUAL.search(title or "")), bool(TITLE_FIRM.search(title or ""))
    if t_ind != t_firm:
        return INDIVIDUAL if t_ind else FIRM
    if not t_ind and not t_firm:
        if GOODS_WORKS.search(title or "") and not CONSULTING.search(title or ""):
            return FIRM  # goods and works are always bid by companies
        if JOB_TITLE.search((title or "").strip(" .")):
            return INDIVIDUAL
    head = (detail or "")[:1500]
    d_ind, d_firm = bool(TITLE_INDIVIDUAL.search(head)), bool(TITLE_FIRM.search(head))
    if d_ind != d_firm:
        return INDIVIDUAL if d_ind else FIRM
    return UNKNOWN


def is_relevant(title: str, detail: str = "", cfg: Optional[dict] = None) -> bool:
    """False for results a consulting team does not want. config.relevance (all optional):
        enabled: true                 set false to keep everything
        skip_goods_works: true        drop supply / construction / repair notices with no consulting angle
        include: [health, nutrition]  keep only notices mentioning one of these words
        exclude: [vehicle, catering]  always drop notices mentioning one of these words
    """
    cfg = cfg if isinstance(cfg, dict) else {}
    if cfg.get("enabled") is False:
        return True
    text = f"{title} {(detail or '')[:2000]}"
    if any(re.search(rf"\b{re.escape(w)}", text, re.I) for w in cfg.get("exclude") or []):
        return False
    if cfg.get("include") and not any(re.search(rf"\b{re.escape(w)}", text, re.I) for w in cfg["include"]):
        return False
    if cfg.get("skip_goods_works", True) and GOODS_WORKS.search(title or "") and not CONSULTING.search(title or ""):
        return False
    return True
