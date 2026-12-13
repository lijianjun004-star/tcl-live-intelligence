import unittest
from html.parser import HTMLParser
from pathlib import Path

class Visible(HTMLParser):
    def __init__(self):
        super().__init__();self.scope=[];self.visible=[];self.ids={}
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if "id" in a:
            if a["id"] in self.ids:raise ValueError("duplicate id")
            self.ids[a["id"]]=a
        if tag not in ("meta","path","input","img","br","link","hr","source","rect","circle","line"):
            self.scope.append((tag,tag in ("style","script","head") or "hidden" in a))
    def handle_endtag(self,tag):
        if self.scope and self.scope[-1][0]==tag:self.scope.pop()
    def handle_data(self,x):
        if not any(hide for tag,hide in self.scope): self.visible.append(x.strip())

class PhoneFallback(unittest.TestCase):
    def setUp(self):
        self.raw=(Path(__file__).resolve().parents[1]/"index.html").read_text()
        self.parser=Visible();self.parser.feed(self.raw)
        self.visible=" ".join(self.parser.visible)
    def test_initial_numbers_have_no_js_dependency(self):
        self.assertIn("静态预览",self.visible)
        self.assertIn("420.00",self.visible)
        self.assertIn("330.00",self.visible)
        self.assertIn("不是实时数据",self.visible)
    def test_no_permanent_loading_state(self):
        self.assertNotIn("正在读取",self.visible)
        self.assertIn("已经打开，不用等",self.visible)
    def test_script_controls_hidden_until_activated(self):
        self.assertIn("hidden",self.parser.ids["topcontrols"])
        self.assertIn("hidden",self.parser.ids["mainnav"])
        self.assertIn("topcontrols').hidden=false",self.raw)

if __name__=="__main__":unittest.main()
