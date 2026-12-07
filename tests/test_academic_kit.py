import tempfile
import json
import unittest
import os
import time
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtWidgets import QApplication
from pathlib import Path
from fireflyccw.writing.templates import apply_academic_template, list_academic_templates, template_tools
from fireflyccw.writing.compliance import audit_academic_compliance, compliance_tools

class AcademicKitTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='firefly-academic-kit-'); self.root=Path(self.tmp.name)
    def tearDown(self): self.tmp.cleanup()
    def test_all_templates_and_non_overwrite(self):
        expected={'cn_thesis','empirical_paper','literature_review','proposal','rebuttal','basic','none'}
        self.assertEqual({x['id'] for x in list_academic_templates()},expected)
        for template_id in expected:
            target=self.root/template_id; target.mkdir(); first=apply_academic_template(target,template_id,title='题目',author='作者')
            self.assertTrue(first['ok']); old=(target/'outline.md').read_text(encoding='utf-8') if (target/'outline.md').exists() else None
            second=apply_academic_template(target,template_id,title='新标题'); self.assertEqual(second['created'],[])
            if old is not None: self.assertEqual((target/'outline.md').read_text(encoding='utf-8'),old)
    def test_template_path_escape_and_tools(self):
        with self.assertRaises(ValueError): apply_academic_template(self.root,'basic',target_dir='../outside')
        self.assertEqual([x.name for x in template_tools(self.root)],['list_academic_templates','apply_academic_template'])
        self.assertEqual(compliance_tools(self.root)[0].name,'audit_academic_compliance')
        self.assertTrue(template_tools(self.root)[1].invoke({'template_id':'basic'})['ok'])
    def test_placeholder_and_punctuation_rules(self):
        (self.root/'bad.md').write_text('这是,中文: (测试) 【待补结果】 TODO: clean\n',encoding='utf-8')
        result=audit_academic_compliance(self.root)
        categories={x['category'] for x in result['issues']}
        self.assertIn('placeholder',categories); self.assertIn('punctuation',categories)

    def test_compliance_positive_rules(self):
        (self.root/'chapter.md').write_text('''# 题目

综上所述，结果为 10ms，p < 0.05。

正文引用 [1] 和 [2-3]。

图 1 展示结果。

图 1：结果图

表 3：结果表

## 空标题

# 参考文献
[1] 一
[3] 三
''',encoding='utf-8')
        result=audit_academic_compliance(self.root); categories={x['category'] for x in result['issues']}
        self.assertTrue({'citation','figure_table','unit_number','ai_cliche','structure'} <= categories); self.assertFalse(result['passed'])
    def test_compliance_ignores_code_formula_urls_links_and_tasks(self):
        (self.root/'safe.md').write_text('''正文链接 [说明](https://example.com/a,b)，公式 $x,y$。

- [ ] 待办

~~~python
print('a,b: (x)')
TODO: code
~~~

https://example.com/a,b
''',encoding='utf-8')
        result=audit_academic_compliance(self.root)
        self.assertFalse(any(x['category'] in {'punctuation','citation','placeholder'} for x in result['issues']))
    def test_project_bridge_and_frontend_entrypoints(self):
        os.environ.setdefault('QTWEBENGINE_CHROMIUM_FLAGS', '--no-sandbox --disable-gpu')
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        app=QApplication.instance() or QApplication([])
        from fireflyccw.conversation.window import ConversationWindow
        from fireflyccw.smoke import OfflineModel
        parent=self.root/'projects'; parent.mkdir()
        window=ConversationWindow(root=self.root,model_factory=lambda mode: OfflineModel(),settings_path=self.root/'.env',settings_environ={})
        try:
            result=json.loads(window.bridge.createProjectFolderWithTemplate(str(parent),'paper','proposal'))
            self.assertTrue(result['ok']); self.assertTrue((parent/'paper'/'drafts'/'01_选题背景与研究意义.md').exists())
            self.assertTrue((parent/'paper'/'writing'/'brief.md').exists())
            html=(Path(__file__).parents[1]/'src/fireflyccw/conversation/web/index.html').read_text(encoding='utf-8')
            js=(Path(__file__).parents[1]/'src/fireflyccw/conversation/web/workspace.js').read_text(encoding='utf-8')
            self.assertIn('project-template-select',html); self.assertIn('compliance-dialog',html); self.assertIn('createProjectFolderWithTemplate',js)
            window.bridge.switchMode('writing'); window.bridge.newConversation(); window.show()
            from PySide6.QtCore import QEventLoop, QTimer
            def js_eval(code):
                loop, values=QEventLoop(), []
                window.view.page().runJavaScript(code, lambda value: (values.append(value), loop.quit()))
                QTimer.singleShot(3000, loop.quit); loop.exec(); return values[0] if values else None
            deadline=time.monotonic()+8
            while time.monotonic()<deadline and not js_eval('Boolean(window.workspaceUI && window.fireflyUIState)'):
                app.processEvents(); time.sleep(.02)
            js_eval('window.workspaceUI.openDialog()')
            deadline=time.monotonic()+5
            while time.monotonic()<deadline and not js_eval('document.getElementById("project-dialog").open'):
                app.processEvents(); time.sleep(.02)
            self.assertTrue(js_eval('document.getElementById("project-dialog").open'))
            self.assertEqual(js_eval('document.getElementById("project-template-select").options.length'),7)
            js_eval('document.getElementById("project-dialog").close(); document.getElementById("explorer-toggle").click()')
            deadline=time.monotonic()+5
            while time.monotonic()<deadline and not js_eval('!document.getElementById("workspace-explorer").hidden'):
                app.processEvents(); time.sleep(.02)
            js_eval('document.getElementById("explorer-audit").click()')
            deadline=time.monotonic()+8
            while time.monotonic()<deadline and not js_eval('document.getElementById("compliance-dialog").open'):
                app.processEvents(); time.sleep(.02)
            self.assertTrue(js_eval('document.getElementById("compliance-dialog").open'))
            deadline=time.monotonic()+8
            while time.monotonic()<deadline and (
                js_eval('document.getElementById("compliance-fix").disabled') or
                js_eval('document.getElementById("compliance-issues").textContent.includes("正在扫描")')
            ):
                app.processEvents(); time.sleep(.02)
            self.assertTrue(js_eval('document.getElementById("compliance-issues").textContent.length > 0'))
            js_eval('document.getElementById("compliance-fix").click()')
            self.assertIn('学术规范', js_eval('document.getElementById("input").value'))
            self.assertFalse(js_eval('document.getElementById("compliance-dialog").open'))

        finally:
            window.review.timer.stop()
            window.shutdown()
            window.close()
            window.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            app.processEvents()

    def test_cross_file_citation_and_exclusions(self):
        (self.root/'draft.md').write_text('正文引用 [1]、[2]。',encoding='utf-8')
        (self.root/'references.md').write_text('''# 参考文献
[1] 一
[2] 二
''',encoding='utf-8')
        (self.root/'skills').mkdir(); (self.root/'skills'/'bad.md').write_text('TODO: ignore',encoding='utf-8')
        result=audit_academic_compliance(self.root); self.assertEqual(result['summary']['errors'],0); self.assertNotIn('/skills/bad.md',result['scanned_files'])

if __name__=='__main__': unittest.main()
