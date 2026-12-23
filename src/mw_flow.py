"""
mw_flow.py
==========
Tuvaldeki otomasyon adımları ve hazır akışlar (motor: deskflow.py).

MainWindow bu mixin'i miras alır; yöntemler `self` üzerinden ana pencerenin durumuna erişir.
"""

from __future__ import annotations

import os

from PySide6.QtCore import QPointF, Qt
from PySide6.QtWidgets import QDialog, QMenu, QMessageBox, QProgressBar, QProgressDialog, QPushButton

import batchredact
import deskflow as wf
from headfoot import HeadFootConfig
from ui import flowlib
from ui.desk import path_key
from ui.flow import step_dialog
from ui.folder import FolderCard
from ui.icons import icon
from ui.ocrdialog import _OcrTask
from ui.pagetools import HeadFootDialog
from ui.pickgrid import Entry
from ui.stamps import image_png_bytes, render_stamp, SCALE as STAMP_SCALE, today
from ui.watermark import WatermarkDialog


class FlowMixin:
    # -- otomasyon akışı -----------------------------------------------------------------
    def _fill_step_menu(self, menu, pos, sources):
        for kind, k in wf.KINDS.items():
            if k.has_in or not sources:
                menu.addAction(icon(k.icon), k.title, lambda kind=kind: self._add_steps([kind], pos, sources))
            if kind == "folder" and not sources:
                menu.addSeparator()
        ready = menu.addMenu("Hazır akışlar")
        ready.setIcon(icon("list"))
        for f in flowlib.load(self.settings):
            ready.addAction(icon("star", "accent"), f["name"], lambda f=f: self._add_flow(f, pos, sources))
        ready.addSeparator()
        for f in flowlib.builtin():
            ready.addAction(f["name"], lambda f=f: self._add_flow(f, pos, sources))
        ready.addSeparator()
        ready.addAction(icon("plus"), "Oluştur ve düzenle…", self.open_flows)
        if self.desk.has_steps():
            ready.addAction(icon("star"), "Tuvaldeki akışı kaydet…", self.save_flow)

    def _step_menu(self, pos, gpos, sources):
        menu = QMenu(self)
        self._fill_step_menu(menu, pos, sources)
        menu.exec(gpos)

    def _step_origin(self):
        """Yeni adımın yeri ve bağlanacağı seçili kart/adımların anahtarları."""
        d = self.desk
        items = d.selected_nodes() or [c for c in d.cards.values() if c.isSelected()]
        items = [i for i in items if d.has_out(i)]
        if items:
            r = d.content_rect(items)
            pos = QPointF(r.right() + 90, r.top())
        else:
            pos = d.canvas.mapToScene(d.canvas.viewport().rect().center())
        return pos, [d.key_of(i) for i in items]

    def _add_step_from_bar(self):
        """Seçili kart ya da adımlar yeni adıma bağlanır."""
        b = self.desk.btn_step
        pos, sources = self._step_origin()
        self._step_menu(pos, b.mapToGlobal(b.rect().bottomLeft()), sources)

    def _add_steps(self, kinds, pos, sources):
        """Adımları soldan sağa bağlı ekler; tek adımın ayarı hemen açılır."""
        new = self._add_flow(flowlib.linear("", [(k, {}) for k in kinds]), pos, sources)
        if len(new) == 1:
            new[0].setSelected(True)
            self._configure_step(new[0])

    def _add_flow(self, flow, pos, sources):
        d = self.desk
        new = d.add_flow(flow, pos, sources)
        d.select([])
        d.ensure_items_visible(new)
        if len(new) > 1:
            todo = sum(not wf.is_ready(n.kind, n.params) for n in new)
            tip = [] if sources or not new[0].spec.has_in else ["Belge ya da klasörü ilk adıma kabloyla bağlayın."]
            tip += ["Turuncu yazılı adımları çift tıklayıp ayarlayın."] if todo else []
            self.toasts.show(" ".join(["Akış eklendi."] + (tip or ["Çalıştırmaya hazır (F5)."])), timeout_ms=7000)
        return new

    # -- hazır akışlar -------------------------------------------------------------------
    def ask_flow(self):
        """Tuvale eklenecek akış ya da None. Testte sahtelenir."""
        dlg = flowlib.FlowDialog(self.settings, self.ask_step, self)
        return dlg.chosen if dlg.exec() == QDialog.DialogCode.Accepted else None

    def open_flows(self):
        flow = self.ask_flow()
        if flow is not None:
            if not self._desk_on:
                self.open_desk()
            pos, sources = self._step_origin()
            self._add_flow(flow, pos, sources)

    def save_flow(self, node=None):
        """Tuvaldeki akışı (node: onun bağlı olduğu akışı) hazır akışlara ekler."""
        d = self.desk
        nodes = [node] if node is not None else d.selected_nodes() or [
            n for n in d.nodes.values() if not isinstance(n, FolderCard)]
        name = self.ask_name("Hazır akış olarak kaydet", "Akışım")
        if not name:
            return
        mine = flowlib.load(self.settings)
        flow = dict(name=flowlib.free_name(name, mine + flowlib.builtin()), **d.flow_of(nodes))
        flowlib.store(self.settings, [flow] + mine)
        self.toasts.show(f"“{flow['name']}” kaydedildi. Alt çubuktaki “Hazır akış” ile yeniden ekleyebilirsiniz.",
                         "success", timeout_ms=7000)

    def _step_docs(self, node):
        """Döndürme adımına gelen dosyalar, o ana kadarki döndürmeleriyle."""
        d, sources = self.desk, self._flow_sources()
        steps = {n.nid: wf.StepSpec(n.kind, n.params, d.flow_inputs(n.nid)) for n in d.nodes.values()}
        run = wf.Runner(steps, sources)

        def reaching(nid):
            return {s.path: s for n in run.upstream(nid) for key in steps[n].inputs + [f"node:{n}"]
                    for s in sources.get(key, [])}
        out = {k: Entry(k, s.title, s.pdf, s.rot) for k, s in reaching(node.nid).items()}
        for nid in run.upstream(node.nid)[1:]:
            if steps[nid].kind == "rotate":
                for k in reaching(nid):
                    out[k].base += wf.turn_of(steps[nid].params, k)
        return list(out.values())

    def _configure_step(self, node):
        if node.kind == "redact" and not node.params.get("marks") and not any(
                batchredact.redactions_of(s) for s in self.sessions):
            self.toasts.show("Önce bir belgede Gizle ya da Bulanıklaştır aracıyla alanı işaretleyin, "
                             "sonra bu adımı çift tıklayın.", "warning", timeout_ms=7000)
            return
        self._docs_for_step = self._step_docs(node) if node.kind == "rotate" else []
        p = self.ask_step(node.kind, node.params)
        self._docs_for_step = []
        if p is not None:
            node.set_params(p)
            self.desk.touch()

    def ask_step(self, kind, params):
        """Adımın yeni ayarları ya da None. Testte sahtelenir."""
        if kind == "watermark":
            cfg = wf.watermark_from_dict(params["cfg"]) if params.get("cfg") else self.state.watermark
            dlg = WatermarkDialog(cfg, 9999, 0, self)
            get = lambda: dict(cfg=wf.watermark_to_dict(dlg.get_config()))  # noqa: E731
        elif kind == "headfoot":
            cfg = wf.headfoot_from_dict(params["cfg"]) if params.get("cfg") else HeadFootConfig()
            dlg = HeadFootDialog(cfg, 9999, "belge.pdf", False, self)
            dlg.findChild(QPushButton, "primary").setText("Tamam")
            get = lambda: dict(cfg=wf.headfoot_to_dict(dlg.get_config()))  # noqa: E731
        else:
            docs = list(getattr(self, "_docs_for_step", []))
            if kind == "redact":
                for s in self.sessions:
                    found = batchredact.redactions_of(s)
                    if found:
                        docs.append((s.title, wf.marks_to_list(batchredact.make_marks(s, found))))
            dlg, get = step_dialog(self, kind, params, self.stamp_lib.all(), docs)
        return get() if dlg.exec() == QDialog.DialogCode.Accepted else None

    def _flow_sources(self):
        """Kaynak anahtarı -> belgeler. Klasördeki dosya zaten açıksa ekrandaki hâli kullanılır."""
        def opened(s, rot=0):
            return wf.Source(s.title, path_key(s.path), s.pdf,
                             {p: list(a) for p, a in s.annotations.items()}, getattr(s, "security", None), rot)
        by_path = {path_key(s.path): s for s in self.sessions}
        out = {f"doc:{k}": [opened(s)] for k, s in by_path.items()}
        skip = [n.params.get("folder") for n in self.desk.nodes.values() if n.kind == "save"]     # çıktılar yeniden alınmasın
        for n in self.desk.folder_cards():
            if os.path.isdir(n.params.get("folder", "")):
                out[f"node:{n.nid}"] = [
                    opened(by_path[k], n.rots.get(k, 0)) if k in by_path else
                    wf.Source(os.path.basename(p), k, rot=n.rots.get(k, 0))
                    for p in wf.folder_files(n.params["folder"], n.params.get("what", "pdf"), skip) for k in [path_key(p)]]
        for g in self.desk.groups():                       # gruba konan klasör kartının içi de grupla gider
            out[f"grp:{g.gid}"] = [opened(c.session) for c in self.desk.reading_order(g.cards())] + [
                s for n in g.nodes() for s in out.get(f"node:{n.nid}", [])]
        return out

    def run_flow(self):
        if not self.desk.nodes:
            self.toasts.show("Çalıştırılacak akış yok. Tuvalde 'Adım ekle' ile başlayın.")
            return
        if getattr(self, "_flow_task", None) is not None:
            return
        self._finish_text_edit()
        d = self.desk
        steps = {n.nid: wf.StepSpec(n.kind, dict(n.params), d.flow_inputs(n.nid)) for n in d.nodes.values()}
        sources = self._flow_sources()
        for n in d.nodes.values():
            n.status, n.bad = "", False
            n.update()
        problem = wf.check(steps, sources)
        if problem is None:
            problem = self._prepare_stamps(steps)
        if problem is not None:
            nid, text = problem
            if not self._desk_on:
                self.open_desk()
            if nid in d.nodes:
                d.nodes[nid].bad = True
                d.nodes[nid].update()
                d.ensure_items_visible([d.nodes[nid]])
            self.toasts.show(text, "warning", timeout_ms=7000)
            return
        env = None
        if any(s.kind == "kvkk" and s.params.get("ocr") for s in steps.values()):
            env = self._ocr_env(True)
            if env is None:
                return
        runner = wf.Runner(steps, sources, self.font_ctx, env)
        self._start_flow(runner)

    def _prepare_stamps(self, steps):
        """Damga görüntüleri arayüz iş parçacığında çizilir. Kütüphaneden silinmiş damga: (adım, açıklama)."""
        for nid, st in steps.items():
            if st.kind != "stamp" or not st.params.get("key"):
                continue
            stamp = next((x for x in self.stamp_lib.all() if x.key() == st.params["key"]), None)
            if stamp is None:
                return nid, f"'{st.params.get('text', '')}' damgası kütüphanede bulunamadı. Adımı yeniden ayarlayın."
            img = render_stamp(stamp, today() if st.params.get("date") else "")
            st.params["_png"] = image_png_bytes(img)
            st.params["_size"] = (img.width() / STAMP_SCALE, img.height() / STAMP_SCALE)
        return None

    def _run_with_progress(self, attr, title, text, total, job, on_done):
        """İşi arka planda, durdurulabilir modal pencereyle çalıştırır; görev `attr` alanında tutulur.
        Çubuk doğrudan güncellenir: QProgressDialog.setValue olayları iç içe işler ve pencere kendi
        çağrısı sürerken silinebilir (çökme)."""
        dlg = QProgressDialog(text, "Durdur", 0, max(1, total), self)
        dlg.setWindowTitle(title)
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        bar = dlg.findChild(QProgressBar)
        task = _OcrTask(job)
        setattr(self, attr, task)                     # çalışırken silinmesin
        dlg.canceled.connect(task.cancel)

        def finish():
            setattr(self, attr, None)
            dlg.canceled.disconnect()
            dlg.close()
            dlg.deleteLater()

        def done(result):
            finish()
            on_done(result)

        def failed(msg):
            finish()
            QMessageBox.critical(self, title, msg)
        task.signals.progress.connect(lambda i, _n: bar.setValue(i) if getattr(self, attr, None) is task else None)
        task.signals.done.connect(done)
        task.signals.failed.connect(failed)
        dlg.show()
        self.threadpool.start(task)

    def _start_flow(self, runner):
        total = sum(runner.count(n) for n, s in runner.steps.items() if s.kind == "save")
        self._run_with_progress("_flow_task", "Otomasyon", "Akış çalışıyor…", total, runner.run, self._flow_done)

    def _flow_done(self, r):
        good = [(n, x) for n, x in r.results if x.out]
        bad = sum(bool(x.error) for _n, x in r.results)
        for nid in {n for n, s in r.steps.items() if s.kind == "save"}:
            node = self.desk.nodes.get(nid)
            if node is not None:
                mine = [x for n, x in r.results if n == nid]
                failed = sum(bool(x.error) for x in mine)
                node.status = f"{sum(bool(x.out) for x in mine)} dosya yazıldı" + (f", {failed} yazılamadı" if failed else "")
                node.bad = bool(failed)
                node.update()
        if good:
            self._toast_saved(f"Akış bitti: {len(good)} dosya yazıldı", os.path.dirname(good[0][1].out), folder=True)
        if r.stopped or bad or not good or any(x.issues for _n, x in r.results):
            text = f"{len(good)} dosya yazıldı, {bad} belge yazılamadı."
            if r.stopped:
                text += " Akış siz durdurunca yarıda kaldı; kalan belgeler işlenmedi."
            self.show_report("Otomasyon: sonuç", batchredact.report_html(
                [x for _n, x in r.results], text + " Özgün dosyalar değişmedi.", "Çıktı"))
