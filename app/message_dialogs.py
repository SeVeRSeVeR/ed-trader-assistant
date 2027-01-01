# -*- coding: utf-8 -*-
"""Безопасные модальные QMessageBox (адаптивные, без выхода за экран).

Зачем (аудит модальных окон по запросу пользователя 2027-01-01/02):
штатные `QMessageBox.information/warning/critical/question` НЕ ограничивают
высоту окна рабочей областью и не имеют прокрутки. Живой замер: сообщение
на 30 строк открывается высотой ~1734 px, на 80 строк — ~4534 px. На экране
1920×1040 (и 1366×720) кнопка «OK» уходит за нижний край экрана — закрыть
окно можно только с клавиатуры. Длинные тексты в программе реальны:
например «Позиция и параметры из игры» передаёт `"\\n\\n".join(applied)`.

Решение: подкласс `SafeMessageBox(QMessageBox)` со статическими методами тех
же имён, что подставляется в `app/window.py` вместо класса Qt. Поведение:

- метод подменён тестом (сравнение с сохранённым оригиналом) — вызов
  отдаётся подменённой функции как есть (моки тестов не ломаются);
- короткое сообщение (`_is_short_message`) — штатный диалог Qt как раньше;
- длинное сообщение — диалог с прокручиваемым текстом, адаптивной шириной
  (отступы от краёв на узком экране, потолок на 2K/4K) и потолком высоты по
  рабочей области; кнопки (Ok / Да-Нет и т.п.) всегда внутри окна.

Экземплярные вызовы (`QMessageBox(self)`, `.setIcon`, `.addButton`, `.exec()`)
не переопределяются — наследуются от Qt (используются с короткими текстами).
"""
from __future__ import annotations

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QMessageBox
                              as _QtMessageBox, QPushButton, QTextEdit,
                              QVBoxLayout)

_QT_METHODS = {
    "information": _QtMessageBox.information,
    "warning": _QtMessageBox.warning,
    "critical": _QtMessageBox.critical,
    "question": _QtMessageBox.question,
}

# Ширина и отступы — те же конвенции, что у текстовых просмотрщиков.
_EDGE_MARGIN = 28
_MAX_INNER_W = 1564
_MIN_INNER_W = 560
_CHROME_H = 240          # запас под ряд кнопок, отступы и заголовок окна
_CHAR_W_PX = 65          # примерная вместимость строки штатного QMessageBox

_BUTTON_NAMES = ("Ok", "Yes", "No", "Save", "Discard", "Cancel", "Close", "Apply")


def _is_short_message(text) -> bool:
    """Влезает ли сообщение в штатный QMessageBox целиком (оценка с запасом).

    Порог ~14 визуальных строк при ~65 символах в строке (≈400–900 символов).
    Это в несколько раз ниже размера, при котором штатное окно уходит за
    экран (замер: 30 строк текста → высота окна 1734 px)."""
    s = str(text or "")
    if len(s) > 1200:
        return False
    nlines = 0
    for ln in s.split("\n"):
        nlines += max(1, -(-len(ln) // _CHAR_W_PX))
    return nlines <= 14


def _max_outer_w() -> int:
    avail_w = QGuiApplication.primaryScreen().availableGeometry().width()
    return max(320, min(avail_w - 2 * _EDGE_MARGIN, _MAX_INNER_W + 56))


def _label_for_flag(flag) -> str:
    """Подпись кнопки — такая же, как у штатного QMessageBox (с локалью Qt)."""
    box = _QtMessageBox()
    try:
        box.setStandardButtons(_QtMessageBox.StandardButton(flag))
        b = box.button(_QtMessageBox.StandardButton(flag))
        if b is not None and b.text():
            return b.text()
    except Exception:  # noqa: BLE001 — резервные подписи ниже
        pass
    finally:
        box.deleteLater()
    return {
        "Ok": "OK", "Yes": "Да", "No": "Нет", "Cancel": "Отмена",
        "Save": "Сохранить", "Close": "Закрыть", "Discard": "Не сохранять",
        "Apply": "Применить",
    }.get(_flag_name(flag), str(flag))


def _flag_name(flag) -> str:
    for name in _BUTTON_NAMES:
        fl = getattr(_QtMessageBox.StandardButton, name)
        if int(fl) == int(flag):
            return name
    return str(flag)


def _flags_list(buttons) -> list:
    """Развернуть битмаск StandardButtons в список конкретных флагов."""
    try:
        bval = int(buttons)
    except Exception:  # noqa: BLE001
        bval = int(_QtMessageBox.StandardButton.Ok)
    flags = []
    for name in _BUTTON_NAMES:
        fl = getattr(_QtMessageBox.StandardButton, name)
        if bval & int(fl):
            flags.append(fl)
    return flags or [_QtMessageBox.StandardButton.Ok]


def _exec_safe_text_dialog(parent, title: str, text: str, kind: str, buttons,
                           default_button) -> int:
    """Модальный диалог с прокруткой и потолком по рабочей области.

    Возвращает `int` значения выбранной кнопки StandardButton (возврат из
    `QDialog.exec()` через `done(int(button))`)."""
    flags = _flags_list(buttons)
    default_btn = default_button if default_button is not None else flags[0]
    if default_btn not in flags:
        default_btn = flags[0]

    dlg = QDialog(parent)
    dlg.setWindowTitle(str(title or ""))
    layout = QVBoxLayout(dlg)

    row = QHBoxLayout()
    icon_px = None
    from PySide6.QtWidgets import QStyle
    if kind == "critical":
        icon_px = dlg.style().standardIcon(
            QStyle.StandardPixmap.SP_MessageBoxCritical).pixmap(32, 32)
    elif kind == "warning":
        icon_px = dlg.style().standardIcon(
            QStyle.StandardPixmap.SP_MessageBoxWarning).pixmap(32, 32)
    elif kind == "information":
        icon_px = dlg.style().standardIcon(
            QStyle.StandardPixmap.SP_MessageBoxInformation).pixmap(32, 32)
    edit = QTextEdit(dlg)
    edit.setReadOnly(True)
    edit.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
    edit.document().setDocumentMargin(8)
    edit.setPlainText(str(text or ""))
    if icon_px is not None and not icon_px.isNull():
        from PySide6.QtCore import Qt
        ic = QLabel(dlg)
        ic.setPixmap(icon_px)
        ic.setAlignment(Qt.AlignmentFlag.AlignTop)
        row.addWidget(ic, 0)
    row.addWidget(edit, 1)
    layout.addLayout(row)

    inner_cap = max(320, _max_outer_w() - 56)
    fm = edit.fontMetrics()
    longest_px = 0
    for ln in str(text or "").split("\n"):
        w_px = fm.horizontalAdvance(ln.expandtabs(4))
        if w_px > longest_px:
            longest_px = w_px
    inner_w = int(min(max(_MIN_INNER_W, longest_px + 40), inner_cap))
    avail_h = QGuiApplication.primaryScreen().availableGeometry().height()
    cap_h = max(200, avail_h - _CHROME_H)
    # Стартовая высота — минимальная; ТОЧНАЯ высота ставится ниже по
    # ФАКТИЧЕСКОЙ высоте документа после показа окна (оценка переносов по
    # средней ширине символа завышала высоту на широких окнах).
    edit.setMinimumHeight(120)
    edit.setMinimumWidth(min(480, inner_w))
    layout.addWidget(edit)

    bar = QHBoxLayout()
    bar.addStretch(1)
    for fl in flags:
        b = QPushButton(_label_for_flag(fl), dlg)
        b.clicked.connect(lambda _checked=False, _fl=fl: dlg.done(int(_fl)))
        bar.addWidget(b)
    layout.addLayout(bar)

    dlg.adjustSize()
    # Адаптивная ширина (отступы по 28 px на узком экране, потолок на 2K/4K).
    target_w = min(max(inner_w + 56, dlg.width()), _max_outer_w())
    dlg.resize(target_w, min(dlg.height(), max(240, avail_h - 40)))
    # Точная подгонка высоты по ФАКТИЧЕСКОЙ высоте документа при реальной
    # ширине поля текста: окно не выше нужного (нет пустого поля под текстом)
    # и не ниже потолка рабочей области (кнопки всегда внутри).
    from PySide6.QtWidgets import QApplication
    dlg.show()
    QApplication.processEvents()
    # Стабилизация размеров итеративно (до 4 проходов): при первом показе окно
    # меняет ширину (переход от sizeHint к target_w), из-за чего высота
    # документа меняется. Каждый проход приводит ширину к target_w, считает
    # высоту документа и ставит высоту поля; цикл заканчивается, когда высота
    # окна перестала меняться между проходами.
    prev_h = -1
    for _ in range(4):
        edit.document().setTextWidth(max(100.0, float(edit.viewport().width())))
        QApplication.processEvents()
        doc_h = float(edit.document().size().height())
        want_edit_h = int(min(max(120, doc_h + 24), cap_h))
        edit.setFixedHeight(want_edit_h)
        dlg.adjustSize()
        if dlg.width() != target_w:
            dlg.resize(target_w, dlg.height())
        QApplication.processEvents()
        if abs(dlg.height() - prev_h) <= 2:
            break
        prev_h = dlg.height()
    QApplication.processEvents()

    # Esc/крестик закрывают штатно (код 0): для question это НЕ согласие
    # (StandardButton.NoButton == Yes ложно), для information/warning код
    # вызывающим не используется.
    rc = int(dlg.exec())
    dlg.deleteLater()
    return rc


class SafeMessageBox(_QtMessageBox):
    """Подкласс QMessageBox с защитой длинных текстов от выхода за экран."""

    @staticmethod
    def _dispatch(kind, parent, title, text, buttons, default_button):
        fn = getattr(_QtMessageBox, kind)
        is_original = (fn is _QT_METHODS[kind])
        if is_original and _is_short_message(text):
            if default_button is None:
                return fn(parent, title, text, buttons)
            return fn(parent, title, text, buttons, default_button)
        if not is_original:
            # Метод подменён тестом (мок) — отдаём вызов как есть.
            if default_button is None:
                return fn(parent, title, text, buttons)
            return fn(parent, title, text, buttons, default_button)
        rc = _exec_safe_text_dialog(parent, title, text, kind, buttons,
                                    default_button)
        return _QtMessageBox.StandardButton(rc)

    @staticmethod
    def information(parent, title, text,
                    buttons=_QtMessageBox.StandardButton.Ok, defaultButton=None):
        return SafeMessageBox._dispatch("information", parent, title, text,
                                        buttons, defaultButton)

    @staticmethod
    def warning(parent, title, text,
                buttons=_QtMessageBox.StandardButton.Ok, defaultButton=None):
        return SafeMessageBox._dispatch("warning", parent, title, text,
                                        buttons, defaultButton)

    @staticmethod
    def critical(parent, title, text,
                 buttons=_QtMessageBox.StandardButton.Ok, defaultButton=None):
        return SafeMessageBox._dispatch("critical", parent, title, text,
                                        buttons, defaultButton)

    @staticmethod
    def question(parent, title, text,
                 buttons=_QtMessageBox.StandardButton.Yes
                 | _QtMessageBox.StandardButton.No,
                 defaultButton=_QtMessageBox.StandardButton.No):
        return SafeMessageBox._dispatch("question", parent, title, text,
                                        buttons, defaultButton)