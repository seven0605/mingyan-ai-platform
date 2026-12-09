"""Choose a single prop image's frame from physical proportions, not a project ID."""
import re


def prop_aspect_ratio(name: str, details: str = "") -> str:
    def measure(labels):
        match=re.search(r'(?:'+labels+r')[约为度：:\s]*([0-9]+(?:\.[0-9]+)?)\s*(厘米|毫米|米|cm|mm|m)',details,re.I)
        if not match:
            return None
        return float(match[1])*{'毫米':.1,'mm':.1,'米':100,'m':100}.get(match[2].lower(),1)
    height=measure('高度|高');width=measure('宽度|宽|腹径|直径')
    if height and width:
        return '16:9' if width/height>1.4 else '9:16' if width/height<.7 else '1:1'
    if re.search('横向|横放|横版',details):return '16:9'
    if re.search('竖向|竖放|立式',details):return '9:16'
    if re.search('瓶|剑|长刀|伞|长枪|杖|棍|长矛|戟',name):return '9:16'
    if re.search('钥匙|长盒|卷轴|算盘|长匣',name):return '16:9'
    return '1:1'
