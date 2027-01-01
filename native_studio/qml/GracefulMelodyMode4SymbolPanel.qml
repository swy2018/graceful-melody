/*
 * SPDX-License-Identifier: GPL-3.0-only
 * 丝竹雅韵 (Graceful Melody) — Modular Native Qt6 Studio Component
 */

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls as QQC
import QtQuick.Layouts

import Muse.Ui
import Muse.UiComponents
import MuseScore.AppShell
import MuseScore.NotationScene

ColumnLayout {
    id: mode4Root
    required property var studio

    spacing: 8

    // Personal Handwritten Symbol Mapping Card
    Rectangle {
        id: csCard
        Layout.fillWidth: true
        Layout.margins: 10
        Layout.bottomMargin: 0
        implicitHeight: csCol.implicitHeight + 18
        radius: 8; color: mode4Root.studio.cardBg; border.width: 1; border.color: mode4Root.studio.lineCol

        function submitCustomSymbol() {
            if (mode4Root.studio.controller.addCustomSymbol(csRaw.text, csCan.text, csZh.text, "")) {
                csRaw.text = ""
                csCan.text = ""
                csZh.text = ""
                csRaw.forceActiveFocus()
            }
        }

        ColumnLayout {
            id: csCol
            anchors.fill: parent; anchors.margins: 9; spacing: 7

            Text {
                Layout.fillWidth: true; wrapMode: Text.WordWrap
                text: mode4Root.studio.trFmt("个人手写符号词典（已录 %1 条 · OMR 自动替换）", "Personal Symbol Dict (%1)", [mode4Root.studio.controller.customSymbols.length])
                font.family: mode4Root.studio.uiFont; font.pixelSize: 13; font.bold: true; color: mode4Root.studio.textPrimary
            }

            RowLayout {
                Layout.fillWidth: true; spacing: 5
                QQC.TextField {
                    id: csRaw; objectName: "csRaw"; Layout.fillWidth: true; height: 30
                    placeholderText: mode4Root.studio.tr("手写原字 (如 mit D.)", "Raw (e.g. mit D.)")
                    font.family: mode4Root.studio.uiFont; font.pixelSize: 12; color: mode4Root.studio.textPrimary; placeholderTextColor: mode4Root.studio.textSecondary
                    background: Rectangle { color: mode4Root.studio.fieldBg; radius: 5; border.width: 1; border.color: csRaw.activeFocus ? mode4Root.studio.accentCol : mode4Root.studio.lineCol }
                    onAccepted: csCan.forceActiveFocus()
                    Keys.onEscapePressed: mode4Root.studio.releaseEditorFocus()
                }
                QQC.TextField {
                    id: csCan; objectName: "csCan"; Layout.fillWidth: true; height: 30
                    placeholderText: mode4Root.studio.tr("规范记号 (con sord.)", "Canonical")
                    font.family: mode4Root.studio.uiFont; font.pixelSize: 12; color: mode4Root.studio.textPrimary; placeholderTextColor: mode4Root.studio.textSecondary
                    background: Rectangle { color: mode4Root.studio.fieldBg; radius: 5; border.width: 1; border.color: csCan.activeFocus ? mode4Root.studio.accentCol : mode4Root.studio.lineCol }
                    onAccepted: csZh.forceActiveFocus()
                    Keys.onEscapePressed: mode4Root.studio.releaseEditorFocus()
                }
            }

            RowLayout {
                Layout.fillWidth: true; spacing: 5
                QQC.TextField {
                    id: csZh; objectName: "csZh"; Layout.fillWidth: true; height: 30
                    placeholderText: mode4Root.studio.tr("中文释义（回车直接录入）", "Meaning (Enter to add)")
                    font.family: mode4Root.studio.uiFont; font.pixelSize: 12; color: mode4Root.studio.textPrimary; placeholderTextColor: mode4Root.studio.textSecondary
                    background: Rectangle { color: mode4Root.studio.fieldBg; radius: 5; border.width: 1; border.color: csZh.activeFocus ? mode4Root.studio.accentCol : mode4Root.studio.lineCol }
                    onAccepted: csCard.submitCustomSymbol()
                    Keys.onEscapePressed: mode4Root.studio.releaseEditorFocus()
                }
                Rectangle {
                    implicitWidth: Math.max(68, addSymTxt.implicitWidth + 16); height: 30; radius: 5; color: addSymMa.containsMouse ? mode4Root.studio.accentHover : mode4Root.studio.accentCol
                    Text { id: addSymTxt; anchors.centerIn: parent; text: mode4Root.studio.tr("+ 录入", "+ Add"); font.family: mode4Root.studio.uiFont; font.pixelSize: 12; font.bold: true; color: "#FFFFFF" }
                    MouseArea {
                        id: addSymMa; objectName: "addSymMa"; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                        onClicked: csCard.submitCustomSymbol()
                    }
                }
            }

            // Capped scrollable personal symbols list so 10+ entries NEVER crush dictionary below!
            Flickable {
                visible: mode4Root.studio.controller.customSymbols.length > 0
                Layout.fillWidth: true
                Layout.preferredHeight: Math.min(136, csListCol.implicitHeight)
                Layout.maximumHeight: 136
                contentWidth: width
                contentHeight: csListCol.implicitHeight
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                QQC.ScrollBar.vertical: QQC.ScrollBar { policy: QQC.ScrollBar.AsNeeded }

                ColumnLayout {
                    id: csListCol
                    width: parent.width
                    spacing: 5
                    Repeater {
                        model: mode4Root.studio.controller.customSymbols
                        delegate: Rectangle {
                            id: csRow
                            required property var modelData
                            Layout.fillWidth: true; height: 30; radius: 5
                            color: mode4Root.studio.fieldBg; border.width: 1; border.color: mode4Root.studio.lineCol
                            RowLayout {
                                anchors.fill: parent; anchors.leftMargin: 8; anchors.rightMargin: 6; spacing: 5
                                Text {
                                    Layout.fillWidth: true
                                    text: csRow.modelData.rawLabel + " → " + csRow.modelData.canonical + (csRow.modelData.zhMeaning ? (" (" + csRow.modelData.zhMeaning + ")") : "")
                                    font.family: mode4Root.studio.uiFont; font.pixelSize: 12; color: mode4Root.studio.textPrimary; elide: Text.ElideRight
                                }
                                Rectangle {
                                    implicitWidth: Math.max(40, csUseTxt.implicitWidth + 12); height: 22; radius: 4; color: mode4Root.studio.accentCol
                                    opacity: mode4Root.studio.controller.hasScore ? 1.0 : 0.45
                                    Text { id: csUseTxt; anchors.centerIn: parent; text: mode4Root.studio.tr("写入", "Add"); font.family: mode4Root.studio.uiFont; font.pixelSize: 11; color: "#FFFFFF" }
                                    MouseArea { objectName: "use_" + csRow.modelData.rawLabel; anchors.fill: parent; enabled: mode4Root.studio.controller.hasScore; cursorShape: Qt.PointingHandCursor; onClicked: { mode4Root.studio.controller.insertQuickMarking(csRow.modelData.canonical); mode4Root.studio.releaseEditorFocus() } }
                                }
                                Rectangle {
                                    implicitWidth: 24; height: 22; radius: 4; color: mode4Root.studio.chipBg
                                    Text { anchors.centerIn: parent; text: "✕"; font.pixelSize: 11; color: mode4Root.studio.textSecondary }
                                    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; objectName: "remove_" + csRow.modelData.rawLabel; onClicked: mode4Root.studio.controller.deleteCustomSymbol(csRow.modelData.id) }
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    QQC.TextField {
        id: dictSearchField; objectName: "dictionarySearch"
        Layout.fillWidth: true; Layout.leftMargin: 10; Layout.rightMargin: 10; height: 34
        placeholderText: mode4Root.studio.tr("搜索德/法/意/俄术语或中文释义…", "Search orchestral markings…")
        onTextEdited: mode4Root.studio.dictFilter = text.trim().toLowerCase()
        font.family: mode4Root.studio.uiFont; font.pixelSize: 13; color: mode4Root.studio.textPrimary; placeholderTextColor: mode4Root.studio.textSecondary
        background: Rectangle { color: mode4Root.studio.cardBg; radius: 6; border.width: 1; border.color: dictSearchField.activeFocus ? mode4Root.studio.accentCol : mode4Root.studio.lineCol }
        onAccepted: mode4Root.studio.releaseEditorFocus()
        Keys.onEscapePressed: mode4Root.studio.releaseEditorFocus()
    }

    ListView {
        Layout.fillWidth: true; Layout.fillHeight: true
        Layout.leftMargin: 10; Layout.rightMargin: 10; Layout.bottomMargin: 10
        clip: true; spacing: 6
        model: {
            const query = mode4Root.studio.dictFilter
            if (!query.length) return mode4Root.studio.controller.theoryTerms
            return mode4Root.studio.controller.theoryTerms.filter(function(row) {
                return [row.term, row.zh, row.en, row.aliases].some(function(value) {
                    return String(value).toLowerCase().indexOf(query) >= 0
                })
            })
        }
        onModelChanged: positionViewAtBeginning()

        delegate: Rectangle {
            id: td
            required property var modelData
            width: ListView.view.width
            height: 58
            radius: 6; color: mode4Root.studio.cardBg; border.width: 1; border.color: mode4Root.studio.lineCol

            RowLayout {
                anchors.fill: parent; anchors.margins: 8; spacing: 8
                ColumnLayout {
                    Layout.fillWidth: true; spacing: 2
                    RowLayout {
                        spacing: 8
                        Text { text: td.modelData.term; font.family: mode4Root.studio.uiFont; font.pixelSize: 14; font.bold: true; font.italic: true; color: mode4Root.studio.accentCol }
                        Text { Layout.fillWidth: true; elide: Text.ElideRight; text: mode4Root.studio.tr(td.modelData.zh, td.modelData.en); font.family: mode4Root.studio.uiFont; font.pixelSize: 13; color: mode4Root.studio.textPrimary }
                    }
                    Text { text: td.modelData.aliases; font.family: mode4Root.studio.uiFont; font.pixelSize: 11; color: mode4Root.studio.textSecondary; elide: Text.ElideRight; Layout.fillWidth: true }
                }
                Rectangle {
                    implicitWidth: Math.max(58, termAddTxt.implicitWidth + 16); height: 28; radius: 5; color: mode4Root.studio.accentCol
                    opacity: mode4Root.studio.controller.hasScore ? 1.0 : 0.45
                    Text { id: termAddTxt; anchors.centerIn: parent; text: mode4Root.studio.tr("写入", "Add"); font.family: mode4Root.studio.uiFont; font.pixelSize: 12; font.bold: true; color: "#FFFFFF" }
                    MouseArea { objectName: "term_" + td.modelData.term; anchors.fill: parent; enabled: mode4Root.studio.controller.hasScore; cursorShape: Qt.PointingHandCursor; onClicked: { mode4Root.studio.controller.insertQuickMarking(td.modelData.term); mode4Root.studio.releaseEditorFocus() } }
                }
            }
        }
    }
}
