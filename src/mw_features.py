"""
mw_features.py
==============
Seyrek özellikleri açıp kapatma (Ayarlar › Özellikler). Kapalı özellik menülerde, kısayollarda ve çubuklarda
görünmez; aramada "Özelliği aç: …" olarak bulunur. Belgelere ve kayıtlı verilere dokunulmaz.

MainWindow bu mixin'i miras alır; yöntemler `self` üzerinden ana pencerenin durumuna erişir.
"""

from __future__ import annotations

import json
from typing import NamedTuple, Tuple

from ui.palette import Command


class Feature(NamedTuple):
    title: str
    about: str
    default: bool
    actions: Tuple[str, ...]            # menü eylemlerinin metinleri
    keywords: str = ""


FEATURES = {
    "reader": Feature("Okuma ve sunum modu", "Okuma ekranı, Dinle, okuma süresi ve sunum (F9, Shift+F5)", True,
                      ("Okuma modu", "Sunum modu"), "oku dinle ses sunum"),
    "flow": Feature("Otomasyon", "Tuvalde kablolu adımlar, hazır akışlar ve iş akışı şablonları (F5)", False,
                    ("Otomasyon akışını çalıştır", "Hazır akışlar…", "İş akışı şablonları…"), "akış toplu adım şablon"),
    "forms": Feature("Form alanı oluşturma", "Doldurulabilir alan ekleme aracı (F). Form doldurmak her zaman açıktır", False,
                     ("Yeni form alanı (araç)", "Seçili alanın özellikleri…", "Seçili alanı sil"), "form alanı tasarım onay kutusu"),
    "bates": Feature("Bates numaralandırma", "Hukuk dosyaları için sıralı belge numarası", False,
                     ("Bates numaralandır…", "Bates numaralı PDF olarak kaydet…"), "bates numara"),
    "a11y": Feature("Erişilebilirlik denetimi", "Ekran okuyucu uyumu için rapor ve düzeltmeler", False,
                    ("Erişilebilirlik denetimi…",), "erişilebilirlik ekran okuyucu"),
    "project": Feature("Proje dosyası (JSON)", "İşaretleri PDF'ten ayrı bir proje dosyasında saklama", False,
                       ("Projeyi kaydet (JSON)…", "Projeyi kaydet (JSON)", "Proje aç (JSON)…"), "proje json"),
}


class FeaturesMixin:
    def feature(self, key: str) -> bool:
        v = self.settings.value(f"features/{key}")
        return FEATURES[key].default if v is None else str(v).lower() == "true"

    def set_feature(self, key: str, on: bool):
        self.settings.setValue(f"features/{key}", bool(on))
        for w in type(self).windows or [self]:
            w.apply_features()

    def _keep_used_features(self):
        """Güncellemeden önce kurulmuş otomasyon akışı varsa özellik kapalı gelmesin."""
        if self.settings.value("features/flow") is not None:
            return
        try:
            nodes = (json.loads(str(self.settings.value("deskLayout", "") or "{}")).get("flow") or {}).get("nodes") or []
            used = any(n.get("kind") != "folder" for n in nodes)
        except (ValueError, AttributeError):
            used = False
        if used or self.settings.value("flowTemplates"):
            self.settings.setValue("features/flow", True)

    def apply_features(self):
        """Özellik ayarlarını menülere, kısayollara ve çubuklara yansıtır."""
        self._keep_used_features()
        hidden = {t: not self.feature(k) for k, f in FEATURES.items() for t in f.actions}

        def walk(menu):
            for a in menu.actions():
                sub = a.menu()
                if sub is not None:
                    walk(sub)
                    if sub.title() == "Proje":
                        a.setVisible(self.feature("project"))
                elif a.text() in hidden:
                    a.setVisible(not hidden[a.text()])

        for _title, menu in self._menus:
            walk(menu)
        walk(self.export_menu)
        self.act_form_tool.setVisible(self.feature("forms"))
        for k in ("step", "flows"):
            self.desk.dock_buttons[k].setVisible(self.feature("flow"))
        self.desk._relayout()
        self._show_center()

    def _tool_shortcut_key(self, key: str):
        """Tek harfli araç tuşu (okuma modunda aynı harfler okuma komutlarıdır)."""
        if key == "form" and not self._reader_on and not self.feature("forms"):
            return
        self._tool_shortcut(key)

    def feature_commands(self):
        """Arama kutusu: kapalı özellikler bulunabilsin ve oradan açılabilsin."""
        return [Command(f"Özelliği aç: {f.title}", lambda k=k: self._enable_feature(k), "Ayarlar › Özellikler", "settings",
                        keywords=f"{f.keywords} {' '.join(f.actions)}".lower())
                for k, f in FEATURES.items() if not self.feature(k)]

    def _enable_feature(self, key: str):
        self.set_feature(key, True)
        self.toasts.show(f"{FEATURES[key].title} açıldı. Kapatmak için: Ayarlar › Özellikler.", "success")
