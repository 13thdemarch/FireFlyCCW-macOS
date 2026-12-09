"""Deterministic, token-free academic manuscript preflight checks."""
from __future__ import annotations
import re
from collections import Counter, defaultdict
from pathlib import Path
from fireflyccw.writing.exporter import _is_link_or_reparse, _safe_relative
from ..i18n import tr
TEXT_SUFFIXES={".md",".markdown",".txt",".tex"}; EXCLUDED={"skills","exports"}; MAX_BYTES=5*1024*1024

def _mask(text):
    chars=list(text); spans=[]; lines=text.splitlines(True); offset=0; fence=None
    for i,line in enumerate(lines):
        m=re.match(r"^\s*(?:\x60\x60\x60+|~~~+)",line)
        if m and fence is None: fence=m.group(0).strip()[0]; spans.append([offset,None])
        elif m and fence is not None and m.group(0).strip()[0]==fence: spans[-1][1]=offset+len(line); fence=None
        if i==0 and line.strip()=="---":
            end=offset+len(line)
            for nxt in lines[1:]:
                end+=len(nxt)
                if nxt.strip()=="---": break
            spans.append([offset,end])
        if re.fullmatch(r"[|\s:-]+",line.strip()) and "|" in line: spans.append([offset,offset+len(line)])
        offset+=len(line)
    if fence is not None: spans[-1][1]=len(text)
    spans += [[m.start(),m.end()] for m in re.finditer(r"\x60[^\x60\n]*\x60|\$\$[\s\S]*?\$\$|\$(?!\s)[^$\n]+?\$|https?://[^\s)>]+",text)]
    spans += [[m.start(),m.end()] for m in re.finditer(r"\[[^\]\n]+\]\([^\)\n]+\)",text)]
    for start,end in spans:
        end=len(chars) if end is None else end
        for i in range(start,min(end,len(chars))):
            if chars[i]!='\n': chars[i]=' '
    return ''.join(chars)

def _issue(file,line,severity,category,message,snippet,suggestion):
    return {"file":file,"line":line,"severity":severity,"category":category,"message":message,"snippet":snippet.strip()[:240],"suggestion":suggestion}

def _files(root,target):
    if target.is_file():
        if _is_link_or_reparse(target):
            raise ValueError(tr("体检目标不能是符号链接或 Windows 重解析点。"))
        if target.stat().st_size > MAX_BYTES:
            raise ValueError(tr("体检目标文件超过 5 MB 上限。"))
        return [target] if target.suffix.lower() in TEXT_SUFFIXES else []
    result=[]
    for p in target.rglob('*'):
        if _is_link_or_reparse(p) or not p.is_file() or p.suffix.lower() not in TEXT_SUFFIXES: continue
        rel=p.relative_to(root)
        if any(x.startswith('.') or x in EXCLUDED for x in rel.parts) or p.stat().st_size>MAX_BYTES: continue
        result.append(p)
    return sorted(result)

def audit_academic_compliance(files_root:Path,target_path:str='/',*,citation_style:str='auto')->dict:
    if not isinstance(citation_style, str):
        raise ValueError(tr("当前仅支持数字/顺序引用格式：auto、GB/T 7714-2015、IEEE、numeric。"))
    normalized_style = citation_style.strip().lower()
    accepted_styles = {"auto", "numeric", "gb/t 7714", "gb/t 7714-2015", "gb7714", "gbt7714", "ieee"}
    if normalized_style not in accepted_styles:
        raise ValueError(tr("当前仅支持数字/顺序引用格式：auto、GB/T 7714-2015、IEEE、numeric。"))
    root=Path(files_root).expanduser().resolve(); target=_safe_relative(root,target_path)
    if not target.exists(): raise ValueError(tr("体检目标不存在。"))
    paths=_files(root,target); texts={}; clean={}
    for p in paths:
        try: texts[p]=p.read_text(encoding='utf-8')
        except UnicodeDecodeError: texts[p]=p.read_text(encoding='gb18030')
        clean[p]=_mask(texts[p])
    rel=lambda p:'/'+p.relative_to(root).as_posix(); issues=[]
    # i18n: not-user-visible — technical matching pattern/label.
    placeholder=re.compile(r"【待补[^】]*】|\[TODO[^\]]*\]|\b(?:TODO:|TBD|FIXME)\b",re.I)
    units=re.compile(r'(?<![\w.])(\d+(?:\.\d+)?)(ms|kg|km|cm|mm|Hz|GHz|MHz|GB|MB|mol|mL|nm)\b')
# i18n: not-user-visible — Chinese cliché keys used for matching.
    cliches={"综上所述":tr("直接写出由证据支持的结论。"),"不难发现":tr("改为具体说明观察到的现象。"),"值得一提的是":tr("删除套话并直接陈述事实。"),"值得注意的是":tr("直接写出需要限定的事实。"),"总而言之":tr("删除套话并保留结论。"),"随着……的飞速发展":tr("改为给出时间、范围和证据。"),"具有里程碑意义":tr("改为可核验的影响或指标。"),"开创性":tr("改为具体贡献并给出比较依据。"),"史无前例":tr("改为可核验的时间范围或比较对象。"),"groundbreaking":"replace with a specific, evidenced contribution","revolutionary":"replace with a measurable change","unprecedented":"state the comparison set and evidence"}
    for p,text in texts.items():
        rawlines=text.splitlines(); lines=clean[p].splitlines()
        for no,line in enumerate(lines,1):
            raw=rawlines[no-1] if no<=len(rawlines) else line
            if placeholder.search(line): issues.append(_issue(rel(p),no,'error','placeholder',tr("发现未清理的待补/任务占位标记。"),raw,tr("补充真实内容，或在提交前删除占位标记。")))
            if re.search(r'[\u4e00-\u9fff],[\u4e00-\u9fff]|[\u4e00-\u9fff],[^\x00-\x7f]',line) or re.search(r'[\u4e00-\u9fff];|;[\u4e00-\u9fff]|[\u4e00-\u9fff]:|:[\u4e00-\u9fff]|[\u4e00-\u9fff][()]|[()][\u4e00-\u9fff]',line):
                issues.append(_issue(rel(p),no,'warning','punctuation',tr("中文语境混用英文半角标点。"),raw,tr("按中文语境改用全角逗号、分号、冒号和括号。")))
            if units.search(line): issues.append(_issue(rel(p),no,'info','unit_number',tr("数值与单位之间缺少空格。"),raw,tr("在数值与单位之间保留一个空格，例如 10 ms。")))
            if re.search(r'\bp\s*[<=>]\s*0?\.\d+',line,re.I): issues.append(_issue(rel(p),no,'info','unit_number',tr("统计 p 值建议统一格式并说明检验。"),raw,tr("统一使用斜体 p、比较符号和小数位，并在方法中说明检验。")))
            for phrase,suggestion in cliches.items():
                if phrase.lower() in line.lower(): issues.append(_issue(rel(p),no,'info','ai_cliche',tr("检测到模板化或夸大表达：{value}。", value=phrase),raw,suggestion))
        for idx,masked in enumerate(lines):
            raw=rawlines[idx] if idx<len(rawlines) else masked
            m=re.match(r'^\s*(#{1,6})\s+(.+?)\s*$',masked)
            if not m: continue
            level=len(m.group(1)); body=False; j=idx+1
            while j<len(rawlines) and not rawlines[j].strip(): j+=1
            while j<len(rawlines):
                nxt_line=lines[j] if j<len(lines) else rawlines[j]
                nxt=re.match(r'^\s*(#{1,6})\s+',nxt_line)
                if nxt and len(nxt.group(1))<=level: break
                if rawlines[j].strip() and not nxt: body=True; break
                j+=1
            if not body: issues.append(_issue(rel(p),idx+1,'warning','structure',tr("标题下没有实质正文。"),raw,tr("补充该节正文，或删除空标题。")))
    cite=re.compile(r'(?<![A-Za-z0-9_])\[(\d+(?:\s*(?:,\s*\d+|-\s*\d+))*)\](?!\()'); used=defaultdict(list); refs=defaultdict(list)
    for p,text in texts.items():
        rawlines=text.splitlines(); masked_lines=clean[p].splitlines()
        inrefs=p.stem.lower() in {'references','reference','bibliography'}; ref_level=0
        for no,raw in enumerate(rawlines,1):
            masked=masked_lines[no-1] if no<=len(masked_lines) else ''
            hm=re.match(r'^\s*(#{1,6})\s+(.+?)\s*$',masked)
            if hm:
                # i18n: not-user-visible — heading pattern.
                if re.fullmatch(r"(?:参考文献|References|Bibliography)",hm.group(2),re.I):
                    inrefs=True; ref_level=len(hm.group(1)); continue
                if inrefs and ref_level and len(hm.group(1))<=ref_level:
                    inrefs=False; ref_level=0
            m=re.match(r'^\s*\[(\d+)\]',raw) if inrefs else None
            if m: refs[int(m.group(1))].append((p,no,raw)); continue
            if inrefs: continue
            for cm in cite.finditer(masked):
                expr=cm.group(1); nums=[int(x) for x in re.findall(r'\d+',expr)]
                for a,b in re.findall(r'(\d+)\s*-\s*(\d+)',expr): nums.extend(range(int(a),int(b)+1))
                for n in nums: used[n].append((p,no,raw))
    for n,occ in sorted(used.items()):
        if n not in refs:
            p,no,raw=occ[0]; issues.append(_issue(rel(p),no,'error','citation',tr("正文引用 [{n}] 未找到对应参考文献条目。", n=n),raw,tr("补充对应文末条目，或修正正文编号。")))
    for n,occ in sorted(refs.items()):
        p,no,raw=occ[-1]
        if len(occ)>1: issues.append(_issue(rel(p),no,'warning','citation',tr("参考文献编号 [{n}] 重复。", n=n),raw,tr("每个顺序编码只能对应一个参考文献条目。")))
        if n not in used:
            p,no,raw=occ[0]; issues.append(_issue(rel(p),no,'warning','citation',tr("参考文献 [{n}] 未在正文引用。", n=n),raw,tr("删除未使用条目，或在正文补充准确引用。")))
    if refs and sorted(refs)!=list(range(1,max(refs)+1)):
        p,no,raw=next(iter(refs.values()))[0]; issues.append(_issue(rel(p),no,'warning','citation',tr("参考文献编号存在跳号。"),raw,tr("按实际正文引用重新连续编号。")))
    # i18n: not-user-visible — technical matching pattern/label.
    label=re.compile(r"(?i)(图|表|fig\.?|table)\s*([0-9]+(?:[-.][0-9]+)?)"); labels=defaultdict(lambda:{'caption':[],'mention':[]})
    for p,text in texts.items():
        for no,line in enumerate(clean[p].splitlines(),1):
            for m in label.finditer(line):
                # i18n: not-user-visible — technical matching pattern/label.
                kind="图" if m.group(1).lower().startswith(("图",'fig')) else "表"; key=kind+' '+m.group(2).replace('.','-'); iscap=bool(re.match(r"^\s*(?:[*_>#\s]*)?(?:图|表|Fig\.?|Table)\s*[0-9]+(?:[-.][0-9]+)?\s*(?:[:：.]|$)",line,re.I))
                labels[key]['caption' if iscap else 'mention'].append((p,no,line))
    for key,data in labels.items():
        if len(data['caption'])>1:
            p,no,line=data['caption'][-1]; issues.append(_issue(rel(p),no,'warning','figure_table',tr("题注编号 {key} 重复。", key=key),line,tr("确保每个图表编号只有一个题注。")))
        if data['caption'] and not data['mention']:
            p,no,line=data['caption'][0]; issues.append(_issue(rel(p),no,'warning','figure_table',tr("{key} 有题注但正文未提及。", key=key),line,tr("在正文先引出该图表，再出现题注。")))
    # i18n: not-user-visible — technical matching pattern/label.
    for kind in ("图","表"):
        raw_nums=[k.split()[1] for k,d in labels.items() if k.startswith(kind) and d['caption']]
        nums=sorted(int(x) for x in raw_nums if x.isdigit())
        if nums and nums!=list(range(1,max(nums)+1)):
            p,no,line=next(d['caption'][0] for k,d in labels.items() if k.startswith(kind) and d['caption']); issues.append(_issue(rel(p),no,'warning','figure_table',tr("{kind}编号存在跳号。", kind=tr(kind)),line,tr("按 {kind} 的实际出现顺序连续编号。", kind=tr(kind))))
    counts=Counter(i['severity'] for i in issues); by=Counter(i['category'] for i in issues); chars=sum(len(re.sub(r'\s+','',t)) for t in texts.values())
    return {'ok':True,'target_path':target_path,'citation_style':normalized_style,'scanned_files':[rel(p) for p in paths],'summary':{'total':len(issues),'errors':counts['error'],'warnings':counts['warning'],'infos':counts['info'],'by_category':dict(by),'characters':chars},'issues':issues,'passed':counts['error']==0}

def compliance_tools(files_root:Path)->list:
    from langchain_core.tools import tool
    root=Path(files_root).resolve()
    @tool('audit_academic_compliance')
    def audit_academic_compliance_tool(target_path:str='/',citation_style:str='auto')->dict:
        """对当前项目执行零 Token 学术规范体检。"""
        try: return audit_academic_compliance(root,target_path,citation_style=citation_style)
        except (OSError,ValueError) as error: return {'ok':False,'target_path':target_path,'scanned_files':[],'summary':{'total':0,'errors':1,'warnings':0,'infos':0,'by_category':{}},'issues':[{'file':target_path,'line':0,'severity':'error','category':'structure','message':str(error),'snippet':'','suggestion':tr("修正扫描路径后重试。")}],'passed':False}
    return [audit_academic_compliance_tool]
