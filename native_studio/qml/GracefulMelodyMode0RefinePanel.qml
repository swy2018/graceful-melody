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

Item {
    id: mode0Root
    required property var studio
    property alias scopeRangeInput: scopeRangeInput

    // Sub-view A: Native Photoshop UndoHistoryPanel
    UndoHistoryPanel {
        anchors.fill: parent
        anchors.margins: 8
        visible: mode0Root.studio.controller.showHistoryTab
    }

    // Sub-view B: Instant C++20 Studio Inspector
    Flickable {
        anchors.fill: parent
        visible: !mode0Root.studio.controller.showHistoryTab
        contentWidth: width
        contentHeight: editCol.implicitHeight + 24
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        QQC.ScrollBar.vertical: QQC.ScrollBar { policy: QQC.ScrollBar.AsNeeded }

        ColumnLayout {
            id: editCol
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.margins: 12
            spacing: 11

            // Empty-State Quick-Start Card when no score is loaded yet
            Rectangle {
                objectName: "mode0EmptyStartCard"
                visible: !mode0Root.studio.controller.hasScore
                Layout.fillWidth: true
                implicitHeight: emptyCol.implicitHeight + 22
                radius: 8
                color: mode0Root.studio.cardBg
                border.width: 1.5; border.color: mode0Root.studio.chipActiveBorder

                ColumnLayout {
                    id: emptyCol
                    anchors.fill: parent; anchors.margins: 11; spacing: 8

                    Text {
                        Layout.fillWidth: true; wrapMode: Text.WordWrap
                        text: mode0Root.studio.tr("尚未载入乐谱 — 选择一种方式快速开始", "No Score Open — Choose How to Start")
                        font.family: mode0Root.studio.uiFont; font.pixelSize: 13; font.bold: true; color: mode0Root.studio.textPrimary
                    }
                    Text {
                        Layout.fillWidth: true; wrapMode: Text.WordWrap
                        text: mode0Root.studio.tr("也可直接将 .mscz / .musicxml 乐谱或 PDF / 拍照乐谱拖入中央画布。", "You can also drag-and-drop .mscz / .musicxml scores or PDF / photo scans directly onto the canvas.")
                        font.family: mode0Root.studio.uiFont; font.pixelSize: 11; color: mode0Root.studio.textSecondary
                    }
                    RowLayout {
                        Layout.fillWidth: true; spacing: 6
                        Rectangle {
                            Layout.fillWidth: true; height: 32; radius: 6; clip: true
                            color: qsOpenMa.containsMouse ? mode0Root.studio.accentHover : mode0Root.studio.accentCol
                            Text { anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode0Root.studio.tr("打开电子谱…", "Open Score…"); font.family: mode0Root.studio.uiFont; font.pixelSize: 12; font.bold: true; color: "#FFFFFF" }
                            MouseArea { id: qsOpenMa; objectName: "emptyOpenScoreBtn"; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: mode0Root.studio.controller.triggerOpenScore() }
                        }
                        Rectangle {
                            Layout.fillWidth: true; height: 32; radius: 6; clip: true
                            color: qsOmrMa.containsMouse ? mode0Root.studio.chipHover : mode0Root.studio.chipBg
                            border.width: 1; border.color: mode0Root.studio.lineCol
                            Text { anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode0Root.studio.tr("纸谱 AI 识谱", "Scan PDF/Photo"); font.family: mode0Root.studio.uiFont; font.pixelSize: 12; font.bold: true; color: mode0Root.studio.textPrimary }
                            MouseArea { id: qsOmrMa; objectName: "emptyGoOmrBtn"; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: mode0Root.studio.controller.activeMode = 1 }
                        }
                    }
                    Rectangle {
                        Layout.fillWidth: true; implicitHeight: Math.max(28, emptyDemoTxt.implicitHeight + 10); radius: 6; clip: true
                        color: qsDemoMa.containsMouse ? mode0Root.studio.chipHover : mode0Root.studio.fieldBg
                        border.width: 1; border.color: mode0Root.studio.lineCol
                        Text { id: emptyDemoTxt; anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter; anchors.leftMargin: 8; anchors.rightMargin: 8; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap; text: mode0Root.studio.tr("打开演示谱《D大调卡农》", "Open Demo: Canon in D"); font.family: mode0Root.studio.uiFont; font.pixelSize: 11; color: mode0Root.studio.textSecondary }
                        MouseArea { id: qsDemoMa; objectName: "emptyDemoScoreBtn"; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: mode0Root.studio.controller.openDemoScore() }
                    }
                }
            }

            // Card 0: Unified Target Scope (Applies clearly to BOTH Clef & Transpose!)
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: scopeCard.implicitHeight + 20
                radius: 8
                color: mode0Root.studio.cardBg
                border.width: 1; border.color: mode0Root.studio.lineCol

                ColumnLayout {
                    id: scopeCard
                    anchors.fill: parent; anchors.margins: 10; spacing: 8

                    RowLayout {
                        Layout.fillWidth: true; spacing: 6
                        Text {
                            text: mode0Root.studio.tr("作用范围", "Target Scope")
                            font.family: mode0Root.studio.uiFont; font.pixelSize: 14; font.bold: true; color: mode0Root.studio.textPrimary
                        }
                        Rectangle {
                            Layout.fillWidth: true
                            height: 22; radius: 5
                            color: mode0Root.studio.fieldBg; border.width: 1; border.color: mode0Root.studio.lineCol
                            Text {
                                anchors.fill: parent; anchors.leftMargin: 6; anchors.rightMargin: 6
                                verticalAlignment: Text.AlignVCenter
                                horizontalAlignment: Text.AlignRight
                                text: mode0Root.studio.currentScopeSummary()
                                font.family: mode0Root.studio.uiFont; font.pixelSize: 11; font.bold: true
                                color: mode0Root.studio.accentCol
                                elide: Text.ElideMiddle
                            }
                        }
                    }

                    // Per-part / staff selector when multi-part full score is open!
                    // Chamber (<= 6 parts): instant 1-click chips; Symphony (> 6 parts): compact searchable-height dropdown
                    Flow {
                        visible: mode0Root.studio.controller.partsList.length > 1 && mode0Root.studio.controller.partsList.length <= 6
                        Layout.fillWidth: true; spacing: 5

                        Rectangle {
                            implicitWidth: allPtLbl.implicitWidth + 14; height: 26; radius: 5
                            color: mode0Root.studio.selectedStaffIndex < 0 ? mode0Root.studio.accentCol : (allPtMa.containsMouse ? mode0Root.studio.chipHover : mode0Root.studio.chipBg)
                            border.width: 1; border.color: mode0Root.studio.selectedStaffIndex < 0 ? mode0Root.studio.accentCol : mode0Root.studio.lineCol
                            Text { id: allPtLbl; anchors.centerIn: parent; text: mode0Root.studio.controller.selectionRangeLabel.length && !scopeRangeInput.text.trim().length ? (mode0Root.studio.tr("所选谱表", "Selected staves")) : (mode0Root.studio.tr("全部声部", "All Parts")); font.family: mode0Root.studio.uiFont; font.pixelSize: 12; font.bold: mode0Root.studio.selectedStaffIndex < 0; color: mode0Root.studio.selectedStaffIndex < 0 ? "#FFFFFF" : mode0Root.studio.textPrimary }
                            MouseArea { id: allPtMa; objectName: "part_all"; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: mode0Root.studio.selectedStaffIndex = -1 }
                        }

                        Repeater {
                            model: mode0Root.studio.controller.partsList
                            delegate: Rectangle {
                                id: ptChip
                                required property int index
                                required property var modelData
                                readonly property bool act: mode0Root.studio.selectedStaffIndex === index
                                implicitWidth: Math.min(130, ptLbl.implicitWidth + 14); height: 26; radius: 5
                                color: act ? mode0Root.studio.accentCol : (ptMa.containsMouse ? mode0Root.studio.chipHover : mode0Root.studio.chipBg)
                                border.width: 1; border.color: act ? mode0Root.studio.accentCol : mode0Root.studio.lineCol
                                Text { id: ptLbl; anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: ptChip.modelData.name; font.family: mode0Root.studio.uiFont; font.pixelSize: 12; font.bold: ptChip.act; color: ptChip.act ? "#FFFFFF" : mode0Root.studio.textPrimary }
                                MouseArea { id: ptMa; objectName: "part_" + ptChip.index; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: mode0Root.studio.selectedStaffIndex = ptChip.index }
                            }
                        }
                    }
                    GracefulMelodyStudioPartCombo {
            studio: mode0Root.studio
                        objectName: "partCombo_edit"
                        visible: mode0Root.studio.controller.partsList.length > 6
                        Accessible.name: mode0Root.studio.tr("选择精修目标声部", "Select target part")
                        model: mode0Root.studio.allPartComboLabels(
                            mode0Root.studio.controller.selectionRangeLabel.length && !scopeRangeInput.text.trim().length
                                ? (mode0Root.studio.tr("所选谱表", "Selected staves"))
                                : mode0Root.studio.trFmt("全部声部（共 %1 声部）", "All Parts (%1)", [mode0Root.studio.controller.partsList.length])
                        )
                        targetIndex: mode0Root.studio.selectedStaffIndex < 0 ? 0 : (mode0Root.studio.selectedStaffIndex + 1)
                        onActivated: function(idx) { mode0Root.studio.selectedStaffIndex = idx <= 0 ? -1 : (idx - 1) }
                    }

                    // Live Canvas Selection Badge (zero-typing range edits!)
                    Rectangle {
                        visible: mode0Root.studio.controller.selectionRangeLabel.length > 0 && scopeRangeInput.text.trim().length === 0
                        Layout.fillWidth: true
                        height: 25; radius: 5
                        color: mode0Root.studio.okBg
                        border.width: 1; border.color: mode0Root.studio.okBorder
                        Text {
                            anchors.centerIn: parent
                            width: parent.width - 12; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight
                            text: "✓ " + mode0Root.studio.controller.selectionRangeLabel + (mode0Root.studio.tr("（下方留空直接生效）", " (leave blank to apply)"))
                            font.family: mode0Root.studio.uiFont; font.pixelSize: 12; font.bold: true
                            color: mode0Root.studio.okText
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true; spacing: 6
                        QQC.TextField {
                            id: scopeRangeInput; objectName: "scopeRangeInput"
                            Layout.fillWidth: true; height: 32
                            placeholderText: mode0Root.studio.controller.selectionRangeLabel.length > 0
                                             ? (mode0Root.studio.tr("留空=画布选区，或填 11-14 / B / B-D", "Blank = selection, or e.g. 11-14 / B-D"))
                                             : (mode0Root.studio.tr("小节 11–14 或排练号 B–D，空=全曲", "Bars 11–14 or B–D, blank=all"))
                            font.family: mode0Root.studio.uiFont; font.pixelSize: 12
                            color: mode0Root.studio.textPrimary; placeholderTextColor: mode0Root.studio.textSecondary
                            background: Rectangle { color: mode0Root.studio.fieldBg; radius: 6; border.width: 1; border.color: scopeRangeInput.activeFocus ? mode0Root.studio.accentCol : mode0Root.studio.lineCol }
                            onAccepted: mode0Root.studio.releaseEditorFocus()
                            Keys.onEscapePressed: mode0Root.studio.releaseEditorFocus()
                        }
                        Rectangle {
                            visible: scopeRangeInput.text.length > 0
                            implicitWidth: Math.max(46, clrScTxt.implicitWidth + 14); height: 32; radius: 6
                            color: clrScMa.containsMouse ? mode0Root.studio.chipHover : mode0Root.studio.chipBg
                            border.width: 1; border.color: mode0Root.studio.lineCol
                            Text { id: clrScTxt; anchors.centerIn: parent; text: mode0Root.studio.tr("清空", "Clear"); font.family: mode0Root.studio.uiFont; font.pixelSize: 12; color: mode0Root.studio.textPrimary }
                            MouseArea { id: clrScMa; objectName: "clrScMa"; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: { scopeRangeInput.text = ""; mode0Root.studio.releaseEditorFocus() } }
                        }
                    }

                    // Native MuseScore Concert Pitch <-> Transposed Pitch Switch (Zero-Latency C++)
                    Rectangle {
                        Layout.fillWidth: true
                        height: 32; radius: 6
                        opacity: mode0Root.studio.controller.hasScore ? 1.0 : 0.45
                        color: mode0Root.studio.controller.isConcertPitch ? mode0Root.studio.okBg : (cpMa.containsMouse ? mode0Root.studio.chipHover : mode0Root.studio.fieldBg)
                        border.width: 1
                        border.color: mode0Root.studio.controller.isConcertPitch ? mode0Root.studio.okBorder : mode0Root.studio.lineCol

                        RowLayout {
                            anchors.fill: parent; anchors.leftMargin: 9; anchors.rightMargin: 9; spacing: 6
                            Text {
                                Layout.fillWidth: true
                                text: mode0Root.studio.controller.isConcertPitch
                                      ? (mode0Root.studio.tr("当前：实音总谱 (Concert Pitch)", "Mode: Concert Pitch (C Score)"))
                                      : (mode0Root.studio.tr("当前：移调总谱 (Transposed)", "Mode: Transposed Pitch"))
                                font.family: mode0Root.studio.uiFont; font.pixelSize: 12; font.bold: true
                                color: mode0Root.studio.controller.isConcertPitch ? mode0Root.studio.okText : mode0Root.studio.textPrimary
                                elide: Text.ElideRight
                            }
                            Text {
                                text: mode0Root.studio.tr("切换 ⇄", "Switch ⇄")
                                font.family: mode0Root.studio.uiFont; font.pixelSize: 12; font.bold: true
                                color: mode0Root.studio.controller.isConcertPitch ? mode0Root.studio.okText : (mode0Root.studio.dark ? "#FFD6DC" : mode0Root.studio.accentCol)
                            }
                        }
                        MouseArea {
                            id: cpMa; objectName: "concertPitchToggle"
                            anchors.fill: parent; hoverEnabled: true; enabled: mode0Root.studio.controller.hasScore
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                mode0Root.studio.controller.toggleConcertPitch()
                                mode0Root.studio.releaseEditorFocus()
                            }
                        }
                    }
                }
            }

            // Card 1: Clef Conversion & Octave Shift
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: clefCard.implicitHeight + 22
                radius: 8
                color: mode0Root.studio.cardBg
                border.width: 1; border.color: mode0Root.studio.lineCol

                ColumnLayout {
                    id: clefCard
                    anchors.fill: parent; anchors.margins: 11; spacing: 9

                    RowLayout {
                        Layout.fillWidth: true
                        Text { Layout.fillWidth: true; text: mode0Root.studio.tr("目标谱号转换", "Clef Conversion"); font.family: mode0Root.studio.uiFont; font.pixelSize: 14; font.bold: true; color: mode0Root.studio.textPrimary }
                        Text { text: mode0Root.studio.tr("内存直改 · 可撤销", "Instant · Undoable"); font.family: mode0Root.studio.uiFont; font.pixelSize: 12; color: mode0Root.studio.textSecondary }
                    }

                    GridLayout {
                        Layout.fillWidth: true; columns: 3; rowSpacing: 6; columnSpacing: 6
                        Repeater {
                            model: [
                                { key: "treble", zh: "高音 G2", en: "Treble G2" },
                                { key: "alto", zh: "中音 C3", en: "Alto C3" },
                                { key: "bass", zh: "低音 F4", en: "Bass F4" },
                                { key: "tenor", zh: "次中音 C4", en: "Tenor C4" },
                                { key: "treble_8va", zh: "高音 8va", en: "Treble 8va" },
                                { key: "treble_8vb", zh: "高音 8vb", en: "Treble 8vb" }
                            ]
                            delegate: Rectangle {
                                id: cc
                                required property var modelData
                                readonly property bool act: mode0Root.studio.selectedClef === modelData.key
                                Layout.fillWidth: true; height: 32; radius: 7
                                color: act ? mode0Root.studio.chipActiveBg : (ccMa.containsMouse ? mode0Root.studio.chipHover : mode0Root.studio.chipBg)
                                border.width: 1; border.color: act ? mode0Root.studio.chipActiveBorder : "transparent"
                                scale: ccMa.pressed ? 0.96 : 1.0
                                Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }
                                Behavior on color { ColorAnimation { duration: 130; easing.type: Easing.OutCubic } }
                                Text { anchors.centerIn: parent; width: parent.width - 6; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode0Root.studio.tr(cc.modelData.zh, cc.modelData.en); font.family: mode0Root.studio.uiFont; font.pixelSize: 13; font.bold: cc.act; color: cc.act ? mode0Root.studio.chipActiveText : mode0Root.studio.textPrimary }
                                MouseArea { id: ccMa; objectName: "clef_" + cc.modelData.key; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: mode0Root.studio.selectedClef = cc.modelData.key }
                            }
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true; spacing: 6
                        Repeater {
                            model: [
                                { val: 0, zh: "原音高", en: "Original" },
                                { val: 1, zh: "+8度", en: "+8va" },
                                { val: -1, zh: "-8度", en: "-8vb" }
                            ]
                            delegate: Rectangle {
                                id: oc
                                required property var modelData
                                readonly property bool act: mode0Root.studio.selectedOctave === modelData.val
                                Layout.fillWidth: true; height: 30; radius: 7
                                color: act ? mode0Root.studio.chipActiveBg : (ocMa.containsMouse ? mode0Root.studio.chipHover : mode0Root.studio.chipBg)
                                border.width: 1; border.color: act ? mode0Root.studio.chipActiveBorder : "transparent"
                                scale: ocMa.pressed ? 0.96 : 1.0
                                Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }
                                Behavior on color { ColorAnimation { duration: 130; easing.type: Easing.OutCubic } }
                                Text { anchors.centerIn: parent; width: parent.width - 6; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode0Root.studio.tr(oc.modelData.zh, oc.modelData.en); font.family: mode0Root.studio.uiFont; font.pixelSize: 13; font.bold: oc.act; color: oc.act ? mode0Root.studio.chipActiveText : mode0Root.studio.textPrimary }
                                MouseArea { id: ocMa; objectName: "octave_" + oc.modelData.val; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: mode0Root.studio.selectedOctave = oc.modelData.val }
                            }
                        }
                    }

                    Rectangle {
                        Layout.fillWidth: true; height: 34; radius: 7
                        opacity: mode0Root.studio.controller.hasScore ? 1.0 : 0.45
                        color: apClefMa.containsMouse ? mode0Root.studio.chipHover : mode0Root.studio.cardBg
                        border.width: 1; border.color: mode0Root.studio.dark ? "#545D6E" : "#D4CCC0"
                        scale: apClefMa.pressed && mode0Root.studio.controller.hasScore ? 0.97 : 1.0
                        Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }
                        Behavior on color { ColorAnimation { duration: 130; easing.type: Easing.OutCubic } }
                        Text {
                            anchors.centerIn: parent
                            text: mode0Root.studio.trFmt("应用转谱号（%1）", "Apply Clef (%1)", [mode0Root.studio.currentScopeSummary()])
                            font.family: mode0Root.studio.uiFont; font.pixelSize: 13; font.bold: true; color: mode0Root.studio.textPrimary
                            elide: Text.ElideRight; width: parent.width - 14; horizontalAlignment: Text.AlignHCenter
                        }
                        MouseArea {
                            id: apClefMa; objectName: "apClefMa"; anchors.fill: parent; hoverEnabled: true; enabled: mode0Root.studio.controller.hasScore; cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                mode0Root.studio.controller.applyClefConversion(mode0Root.studio.selectedClef, mode0Root.studio.selectedOctave, scopeRangeInput.text, mode0Root.studio.selectedStaffIndex)
                                mode0Root.studio.releaseEditorFocus()
                            }
                        }
                    }
                }
            }

            // Card 2: Interval Transposition
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: trCard.implicitHeight + 22
                radius: 8; color: mode0Root.studio.cardBg; border.width: 1; border.color: mode0Root.studio.lineCol

                ColumnLayout {
                    id: trCard
                    anchors.fill: parent; anchors.margins: 11; spacing: 9

                    RowLayout {
                        Layout.fillWidth: true
                        Text { Layout.fillWidth: true; text: mode0Root.studio.tr("音程移调", "Interval Transpose"); font.family: mode0Root.studio.uiFont; font.pixelSize: 14; font.bold: true; color: mode0Root.studio.textPrimary }
                        GracefulMelodyStudioCheckBox { studio: mode0Root.studio;
                            objectName: "keysChk"
                            checked: mode0Root.studio.transposeKeysChecked
                            text: mode0Root.studio.tr("同步移调号", "Transpose Keys")
                            onClicked: mode0Root.studio.transposeKeysChecked = !mode0Root.studio.transposeKeysChecked
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true; spacing: 6
                        QQC.TextField {
                            id: intInput; objectName: "intInput"
                            Layout.fillWidth: true; height: 34
                            text: "P8"
                            placeholderText: mode0Root.studio.tr("如 P8 / -P8 / M2 / P5 / -m3", "e.g. P8, M2, P5, -m3")
                            font.family: mode0Root.studio.uiFont; font.pixelSize: 13
                            color: mode0Root.studio.textPrimary; placeholderTextColor: mode0Root.studio.textSecondary
                            background: Rectangle { color: mode0Root.studio.fieldBg; radius: 6; border.width: 1; border.color: intInput.activeFocus ? mode0Root.studio.accentCol : mode0Root.studio.lineCol }
                            onAccepted: {
                                if (mode0Root.studio.controller.hasScore) mode0Root.studio.controller.applyIntervalTranspose(intInput.text, scopeRangeInput.text, mode0Root.studio.selectedStaffIndex, mode0Root.studio.transposeKeysChecked)
                                mode0Root.studio.releaseEditorFocus()
                            }
                            Keys.onEscapePressed: mode0Root.studio.releaseEditorFocus()
                        }
                        Rectangle {
                            implicitWidth: Math.max(84, apTrTxt.implicitWidth + 18); height: 34; radius: 7
                            opacity: mode0Root.studio.controller.hasScore ? 1.0 : 0.45
                            color: apTrMa.containsMouse ? mode0Root.studio.accentHover : mode0Root.studio.accentCol
                            scale: apTrMa.pressed && mode0Root.studio.controller.hasScore ? 0.96 : 1.0
                            Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }
                            Behavior on color { ColorAnimation { duration: 130; easing.type: Easing.OutCubic } }
                            Text { id: apTrTxt; anchors.centerIn: parent; text: mode0Root.studio.tr("执行移调", "Apply"); font.family: mode0Root.studio.uiFont; font.pixelSize: 13; font.bold: true; color: "#FFFFFF" }
                            MouseArea {
                                id: apTrMa; objectName: "apTrMa"; anchors.fill: parent; hoverEnabled: true; enabled: mode0Root.studio.controller.hasScore; cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    mode0Root.studio.controller.applyIntervalTranspose(intInput.text, scopeRangeInput.text, mode0Root.studio.selectedStaffIndex, mode0Root.studio.transposeKeysChecked)
                                    mode0Root.studio.releaseEditorFocus()
                                }
                            }
                        }
                    }

                    Flow {
                        Layout.fillWidth: true; spacing: 6
                        Repeater {
                            model: [
                                { code: "P8", zh: "+8度", en: "+P8" },
                                { code: "-P8", zh: "-8度", en: "-P8" },
                                { code: "M2", zh: "+大二度(Bb)", en: "+M2 (Bb)" },
                                { code: "-M2", zh: "-大二度", en: "-M2" },
                                { code: "P5", zh: "+纯五度(F)", en: "+P5 (F)" },
                                { code: "-m3", zh: "-小三度(Eb)", en: "-m3" }
                            ]
                            delegate: Rectangle {
                                id: tp
                                required property var modelData
                                implicitWidth: tpLbl.implicitWidth + 16; height: 28; radius: 5
                                opacity: mode0Root.studio.controller.hasScore ? 1.0 : 0.45
                                color: tpMa.containsMouse ? mode0Root.studio.chipHover : mode0Root.studio.chipBg
                                border.width: 1; border.color: mode0Root.studio.lineCol
                                Text { id: tpLbl; anchors.centerIn: parent; text: mode0Root.studio.tr(tp.modelData.zh, tp.modelData.en); font.family: mode0Root.studio.uiFont; font.pixelSize: 12; color: mode0Root.studio.textPrimary }
                                MouseArea {
                                    id: tpMa; objectName: "preset_" + tp.modelData.code; anchors.fill: parent; hoverEnabled: true; enabled: mode0Root.studio.controller.hasScore; cursorShape: Qt.PointingHandCursor
                                    onClicked: {
                                        intInput.text = tp.modelData.code
                                        mode0Root.studio.controller.applyIntervalTranspose(tp.modelData.code, scopeRangeInput.text, mode0Root.studio.selectedStaffIndex, mode0Root.studio.transposeKeysChecked)
                                        mode0Root.studio.releaseEditorFocus()
                                    }
                                }
                            }
                        }
                    }
                }
            }

            // Card 3: Quick Bowing & Dynamics
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: mkCard.implicitHeight + 22
                radius: 8; color: mode0Root.studio.cardBg; border.width: 1; border.color: mode0Root.studio.lineCol

                ColumnLayout {
                    id: mkCard
                    anchors.fill: parent; anchors.margins: 11; spacing: 8
                    RowLayout {
                        Layout.fillWidth: true
                        Text { Layout.fillWidth: true; text: mode0Root.studio.tr("快捷弓法与力度记号", "Quick Markings"); font.family: mode0Root.studio.uiFont; font.pixelSize: 14; font.bold: true; color: mode0Root.studio.textPrimary }
                        Text { text: mode0Root.studio.trFmt("写入 %1", "at %1", [mode0Root.studio.controller.currentMeasureLabel]); font.family: mode0Root.studio.uiFont; font.pixelSize: 12; color: mode0Root.studio.textSecondary }
                    }
                    Flow {
                        Layout.fillWidth: true; spacing: 6
                        Repeater {
                            model: ["pizz.", "arco", "div.", "unis.", "rit.", "a tempo", "con sord.", "sul G", "pp", "p", "mp", "mf", "f", "ff"]
                            delegate: Rectangle {
                                id: mb
                                required property string modelData
                                implicitWidth: Math.max(40, mbLbl.implicitWidth + 16); height: 28; radius: 5
                                opacity: mode0Root.studio.controller.hasScore ? 1.0 : 0.45
                                color: mbMa.containsMouse ? mode0Root.studio.accentCol : mode0Root.studio.chipBg
                                border.width: 1; border.color: mbMa.containsMouse ? mode0Root.studio.accentCol : mode0Root.studio.lineCol
                                Text { id: mbLbl; anchors.centerIn: parent; text: mb.modelData; font.family: mode0Root.studio.uiFont; font.pixelSize: 13; font.italic: true; color: mbMa.containsMouse ? "#FFFFFF" : mode0Root.studio.textPrimary }
                                MouseArea {
                                    id: mbMa; objectName: "mark_" + mb.modelData; anchors.fill: parent; hoverEnabled: true; enabled: mode0Root.studio.controller.hasScore; cursorShape: Qt.PointingHandCursor
                                    onClicked: { mode0Root.studio.controller.insertQuickMarking(mb.modelData); mode0Root.studio.releaseEditorFocus() }
                                }
                            }
                        }
                    }
                }
            }

            // Card 4: Rehearsal Marks Quick Jump
            Rectangle {
                visible: mode0Root.studio.controller.rehearsalMarks.length > 0
                Layout.fillWidth: true
                implicitHeight: rmCard.implicitHeight + 20
                radius: 8; color: mode0Root.studio.cardBg; border.width: 1; border.color: mode0Root.studio.lineCol

                ColumnLayout {
                    id: rmCard
                    anchors.fill: parent; anchors.margins: 11; spacing: 8
                    Text { text: mode0Root.studio.tr("排练号快跳", "Rehearsal Marks"); font.family: mode0Root.studio.uiFont; font.pixelSize: 14; font.bold: true; color: mode0Root.studio.textPrimary }
                    Flow {
                        Layout.fillWidth: true; spacing: 6
                        Repeater {
                            model: mode0Root.studio.controller.rehearsalMarks
                            delegate: Rectangle {
                                id: rb
                                required property var modelData
                                implicitWidth: rbLbl.implicitWidth + 14; height: 28; radius: 5
                                color: rbMa.containsMouse ? mode0Root.studio.accentCol : mode0Root.studio.chipBg
                                border.width: 1; border.color: rbMa.containsMouse ? mode0Root.studio.accentCol : mode0Root.studio.lineCol
                                Text { id: rbLbl; anchors.centerIn: parent; text: rb.modelData.label + " (m." + rb.modelData.measure + ")"; font.family: mode0Root.studio.uiFont; font.pixelSize: 12; font.bold: true; color: rbMa.containsMouse ? "#FFFFFF" : mode0Root.studio.textPrimary }
                                MouseArea { id: rbMa; objectName: "rehearsal_" + rb.modelData.label; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: { mode0Root.studio.controller.jumpToMeasure(rb.modelData.position, 0, true); mode0Root.studio.releaseEditorFocus() } }
                            }
                        }
                    }
                }
            }

            // Card 5: Native Rust Theory Validator
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: rustCard.implicitHeight + 22
                radius: 8; color: mode0Root.studio.cardBg; border.width: 1; border.color: mode0Root.studio.lineCol

                ColumnLayout {
                    id: rustCard
                    anchors.fill: parent; anchors.margins: 11; spacing: 8

                    RowLayout {
                        Layout.fillWidth: true
                        Text { Layout.fillWidth: true; text: mode0Root.studio.tr("乐理与结构校验", "Theory & Structure Check"); font.family: mode0Root.studio.uiFont; font.pixelSize: 14; font.bold: true; color: mode0Root.studio.textPrimary }
                        Rectangle {
                            implicitWidth: Math.max(84, rvTxt.implicitWidth + 18); height: 28; radius: 5
                            opacity: mode0Root.studio.controller.hasScore && !mode0Root.studio.controller.rustValidating ? 1.0 : 0.45
                            color: rvMa.containsMouse ? mode0Root.studio.chipHover : mode0Root.studio.chipBg
                            border.width: 1; border.color: mode0Root.studio.accentCol
                            Text { id: rvTxt; anchors.centerIn: parent; text: mode0Root.studio.controller.rustValidating ? "…" : (mode0Root.studio.tr("立即校验", "Validate")); font.family: mode0Root.studio.uiFont; font.pixelSize: 12; font.bold: true; color: mode0Root.studio.accentCol }
                            MouseArea { id: rvMa; objectName: "rvMa"; anchors.fill: parent; hoverEnabled: true; enabled: mode0Root.studio.controller.hasScore && !mode0Root.studio.controller.rustValidating; cursorShape: Qt.PointingHandCursor; onClicked: mode0Root.studio.controller.runRustTheoryCheck() }
                        }
                    }

                    Text {
                        visible: mode0Root.studio.controller.validationSummary.length > 0
                        Layout.fillWidth: true
                        text: mode0Root.studio.controller.validationSummary
                        font.family: mode0Root.studio.uiFont; font.pixelSize: 13; font.bold: true
                        color: mode0Root.studio.controller.validationPassed ? mode0Root.studio.okText : (mode0Root.studio.dark ? "#FF8A80" : "#C42B1C")
                        wrapMode: Text.WordWrap
                    }

                    Repeater {
                        model: mode0Root.studio.controller.validationIssues
                        delegate: Rectangle {
                            id: issItem
                            required property int index
                            required property var modelData
                            Layout.fillWidth: true
                            implicitHeight: issTxt.implicitHeight + 12
                            radius: 5; color: mode0Root.studio.fieldBg; border.width: 1; border.color: mode0Root.studio.lineCol
                            Text {
                                id: issTxt; anchors.fill: parent; anchors.margins: 6
                                textFormat: Text.PlainText
                                text: issItem.modelData.part + " · " +
                                    (issItem.modelData.measure === "ALL" ? (mode0Root.studio.tr("全声部", "Whole part")) : "m." + issItem.modelData.measure)
                                    + " · " + issItem.modelData.message
                                font.family: mode0Root.studio.uiFont; font.pixelSize: 12; color: mode0Root.studio.textPrimary; wrapMode: Text.WordWrap
                            }
                            MouseArea {
                                objectName: "issue_" + issItem.index
                                anchors.fill: parent
                                enabled: issItem.modelData.canLocate && !mode0Root.studio.controller.isNoteInput
                                cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                                onClicked: {
                                    mode0Root.studio.controller.jumpToMeasure(issItem.modelData.position, issItem.modelData.staffIndex, true)
                                    mode0Root.studio.releaseEditorFocus()
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
