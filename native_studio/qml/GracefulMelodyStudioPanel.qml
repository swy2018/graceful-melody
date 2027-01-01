/*
 * SPDX-License-Identifier: GPL-3.0-only
 * LEGACY / DEPRECATED: Not compiled into GracefulMelody v0.5.0+
 * (superseded by GracefulMelodyCentralHost.qml right contextual panel).
 * Retained intact in source tree for historical reference only.
 * 丝竹雅韵 (Graceful Melody) — Photoshop/Dorico-Grade Right-Side Studio Dock Panel
 * All score operations execute natively in C++20 memory (< 15ms) with full UndoStack History.
 */

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls as QQC
import QtQuick.Layouts

import Muse.Ui
import Muse.UiComponents
import MuseScore.AppShell

Rectangle {
    id: root

    property var navigationSection: null
    property int navigationOrderStart: 0

    property string selectedClef: "treble"
    property int selectedOctave: 0
    property int selectedStaffIndex: -1
    property bool transposeKeysChecked: true

    color: ui.theme.backgroundPrimaryColor

    GracefulMelodyController {
        id: gm
        Component.onCompleted: gm.init()
    }

    readonly property bool zh: gm.isZhLang
    readonly property color cardBg: ui.theme.backgroundSecondaryColor
    readonly property color fieldBg: ui.theme.textFieldColor
    readonly property color lineCol: ui.theme.strokeColor
    readonly property color accentCol: ui.theme.accentColor
    readonly property color textPrimary: gm.isDarkMode ? "#F4F2EC" : "#1B1A18"
    readonly property color textMuted: gm.isDarkMode ? "#B6BDC8" : "#565149"

    Flickable {
        id: scroll
        anchors.fill: parent
        contentWidth: width
        contentHeight: mainCol.implicitHeight + 24
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        QQC.ScrollBar.vertical: QQC.ScrollBar { policy: QQC.ScrollBar.AsNeeded }

        ColumnLayout {
            id: mainCol
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.margins: 10
            spacing: 10

            // =================================================================
            // 1. Live Score Header + Prominent Undo / Redo / History Strip
            // =================================================================
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: headerCol.implicitHeight + 16
                radius: 6
                color: root.cardBg
                border.width: 1
                border.color: root.lineCol

                ColumnLayout {
                    id: headerCol
                    anchors.fill: parent
                    anchors.margins: 8
                    spacing: 8

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 6

                        Rectangle {
                            width: 6
                            height: 16
                            radius: 3
                            color: root.accentCol
                        }

                        StyledTextLabel {
                            Layout.fillWidth: true
                            text: gm.hasScore
                                  ? (gm.scoreTitle + "  ·  m." + gm.currentMeasure + "/" + gm.measureCount)
                                  : (root.zh ? "未打开乐谱" : "No score open")
                            color: root.textPrimary
                            font: ui.theme.bodyBoldFont
                            horizontalAlignment: Text.AlignLeft
                            elide: Text.ElideRight
                        }

                        Rectangle {
                            visible: gm.lastEditLatencyMs > 0
                            implicitWidth: latLbl.implicitWidth + 10
                            implicitHeight: 18
                            radius: 9
                            color: Qt.rgba(0.18, 0.68, 0.42, 0.22)
                            border.width: 1
                            border.color: Qt.rgba(0.18, 0.68, 0.42, 0.55)

                            StyledTextLabel {
                                id: latLbl
                                anchors.centerIn: parent
                                text: gm.lastEditLatencyMs.toFixed(1) + " ms"
                                color: "#4AD68A"
                                font.pixelSize: 10
                                font.bold: true
                            }
                        }
                    }

                    // Prominent Photoshop-grade Undo / Redo / History Row
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 6

                        Rectangle {
                            Layout.fillWidth: true
                            height: 28
                            radius: 4
                            opacity: gm.canUndo ? 1.0 : 0.42
                            color: undoMa.containsMouse && gm.canUndo ? ui.theme.buttonColor : root.fieldBg
                            border.width: 1
                            border.color: root.lineCol

                            StyledTextLabel {
                                anchors.centerIn: parent
                                text: root.zh ? "↶ 撤销" : "↶ Undo"
                                color: root.textPrimary
                                font: ui.theme.bodyBoldFont
                            }

                            MouseArea {
                                id: undoMa
                                anchors.fill: parent
                                hoverEnabled: true
                                enabled: gm.canUndo
                                cursorShape: Qt.PointingHandCursor
                                onClicked: gm.undo()
                            }
                        }

                        Rectangle {
                            Layout.fillWidth: true
                            height: 28
                            radius: 4
                            opacity: gm.canRedo ? 1.0 : 0.42
                            color: redoMa.containsMouse && gm.canRedo ? ui.theme.buttonColor : root.fieldBg
                            border.width: 1
                            border.color: root.lineCol

                            StyledTextLabel {
                                anchors.centerIn: parent
                                text: root.zh ? "↷ 重做" : "↷ Redo"
                                color: root.textPrimary
                                font: ui.theme.bodyBoldFont
                            }

                            MouseArea {
                                id: redoMa
                                anchors.fill: parent
                                hoverEnabled: true
                                enabled: gm.canRedo
                                cursorShape: Qt.PointingHandCursor
                                onClicked: gm.redo()
                            }
                        }

                        Rectangle {
                            implicitWidth: 52
                            height: 28
                            radius: 4
                            color: histSmallMa.containsMouse ? ui.theme.buttonColor : root.fieldBg
                            border.width: 1
                            border.color: root.lineCol

                            StyledTextLabel {
                                anchors.centerIn: parent
                                text: root.zh ? "历史" : "Hist"
                                color: root.textPrimary
                                font: ui.theme.bodyFont
                            }

                            MouseArea {
                                id: histSmallMa
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: gm.toggleHistoryPanel()
                            }
                        }
                    }

                    StyledTextLabel {
                        visible: gm.statusBanner.length > 0
                        Layout.fillWidth: true
                        text: gm.statusBanner
                        color: root.textMuted
                        font.pixelSize: 11
                        horizontalAlignment: Text.AlignLeft
                        wrapMode: Text.WordWrap
                    }

                    // Quick demo opener when no score is loaded
                    Rectangle {
                        visible: !gm.hasScore
                        Layout.fillWidth: true
                        height: 28
                        radius: 4
                        color: demoMa.containsMouse ? Qt.lighter(root.accentCol, 1.1) : root.accentCol

                        StyledTextLabel {
                            anchors.centerIn: parent
                            text: root.zh ? "载入示例总谱（帕赫贝尔《卡农》）" : "Open Demo Score (Canon)"
                            color: "#FFFFFF"
                            font: ui.theme.bodyBoldFont
                        }
                        MouseArea {
                            id: demoMa
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: gm.openDemoScore()
                        }
                    }
                }
            }

            // =================================================================
            // 2. Clef Conversion & Octave Shift (< 10ms in-memory C++)
            // =================================================================
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: clefCol.implicitHeight + 18
                radius: 6
                color: root.cardBg
                border.width: 1
                border.color: root.lineCol

                ColumnLayout {
                    id: clefCol
                    anchors.fill: parent
                    anchors.margins: 9
                    spacing: 7

                    RowLayout {
                        Layout.fillWidth: true
                        StyledTextLabel {
                            Layout.fillWidth: true
                            text: root.zh ? "目标谱号转换" : "Clef Conversion"
                            color: root.textPrimary
                            font: ui.theme.bodyBoldFont
                            horizontalAlignment: Text.AlignLeft
                        }
                        StyledTextLabel {
                            text: root.zh ? "内存直改 · 可撤销" : "Instant Undoable"
                            color: root.textMuted
                            font.pixelSize: 10
                        }
                    }

                    GridLayout {
                        Layout.fillWidth: true
                        columns: 3
                        rowSpacing: 5
                        columnSpacing: 5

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
                                id: clefChip
                                required property var modelData
                                readonly property bool active: root.selectedClef === modelData.key

                                Layout.fillWidth: true
                                height: 27
                                radius: 4
                                color: active ? root.accentCol : (chipMa.containsMouse ? ui.theme.buttonColor : root.fieldBg)
                                border.width: 1
                                border.color: active ? root.accentCol : root.lineCol

                                StyledTextLabel {
                                    anchors.centerIn: parent
                                    text: root.zh ? clefChip.modelData.zh : clefChip.modelData.en
                                    color: clefChip.active ? "#FFFFFF" : root.textPrimary
                                    font: clefChip.active ? ui.theme.bodyBoldFont : ui.theme.bodyFont
                                }

                                MouseArea {
                                    id: chipMa
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: root.selectedClef = clefChip.modelData.key
                                }
                            }
                        }
                    }

                    // Octave shift row
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 5

                        Repeater {
                            model: [
                                { val: 0, zh: "原音高", en: "Original" },
                                { val: 1, zh: "+8度", en: "+8va" },
                                { val: -1, zh: "-8度", en: "-8vb" }
                            ]

                            delegate: Rectangle {
                                id: octChip
                                required property var modelData
                                readonly property bool active: root.selectedOctave === modelData.val

                                Layout.fillWidth: true
                                height: 25
                                radius: 4
                                color: active ? root.accentCol : (octMa.containsMouse ? ui.theme.buttonColor : root.fieldBg)
                                border.width: 1
                                border.color: active ? root.accentCol : root.lineCol

                                StyledTextLabel {
                                    anchors.centerIn: parent
                                    text: root.zh ? octChip.modelData.zh : octChip.modelData.en
                                    color: octChip.active ? "#FFFFFF" : root.textPrimary
                                    font: octChip.active ? ui.theme.bodyBoldFont : ui.theme.bodyFont
                                }

                                MouseArea {
                                    id: octMa
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: root.selectedOctave = octChip.modelData.val
                                }
                            }
                        }
                    }

                    // Measure range + Apply button
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 6

                        QQC.TextField {
                            id: clefRangeField
                            Layout.fillWidth: true
                            height: 28
                            placeholderText: root.zh ? "小节/排练号 (如 11-14 或 B，留空=全曲)" : "Bars or Mark (e.g. 11-14 / B)"
                            color: root.textPrimary
                            placeholderTextColor: root.textMuted
                            font: ui.theme.bodyFont
                            background: Rectangle {
                                color: root.fieldBg
                                radius: 4
                                border.width: 1
                                border.color: clefRangeField.activeFocus ? root.accentCol : root.lineCol
                            }
                        }

                        Rectangle {
                            implicitWidth: 74
                            height: 28
                            radius: 4
                            color: applyClefMa.containsMouse ? Qt.lighter(root.accentCol, 1.12) : root.accentCol

                            StyledTextLabel {
                                anchors.centerIn: parent
                                text: root.zh ? "转谱号" : "Apply"
                                color: "#FFFFFF"
                                font: ui.theme.bodyBoldFont
                            }

                            MouseArea {
                                id: applyClefMa
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: gm.applyClefConversion(root.selectedClef, root.selectedOctave, clefRangeField.text, root.selectedStaffIndex)
                            }
                        }
                    }
                }
            }

            // =================================================================
            // 3. Interval Transposition (< 10ms in-memory C++)
            // =================================================================
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: trCol.implicitHeight + 18
                radius: 6
                color: root.cardBg
                border.width: 1
                border.color: root.lineCol

                ColumnLayout {
                    id: trCol
                    anchors.fill: parent
                    anchors.margins: 9
                    spacing: 7

                    RowLayout {
                        Layout.fillWidth: true
                        StyledTextLabel {
                            Layout.fillWidth: true
                            text: root.zh ? "音程移调" : "Interval Transpose"
                            color: root.textPrimary
                            font: ui.theme.bodyBoldFont
                            horizontalAlignment: Text.AlignLeft
                        }
                        CheckBox {
                            id: keySigCheck
                            checked: root.transposeKeysChecked
                            text: root.zh ? "同步移调号" : "Transpose Keys"
                            onClicked: root.transposeKeysChecked = !root.transposeKeysChecked
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 6

                        QQC.TextField {
                            id: intervalField
                            Layout.fillWidth: true
                            height: 28
                            text: "P8"
                            placeholderText: "P8 / -P8 / M2 / P5 / -m3"
                            color: root.textPrimary
                            placeholderTextColor: root.textMuted
                            font: ui.theme.bodyFont
                            background: Rectangle {
                                color: root.fieldBg
                                radius: 4
                                border.width: 1
                                border.color: intervalField.activeFocus ? root.accentCol : root.lineCol
                            }
                        }

                        Rectangle {
                            implicitWidth: 74
                            height: 28
                            radius: 4
                            color: trApplyMa.containsMouse ? Qt.lighter(root.accentCol, 1.12) : root.accentCol

                            StyledTextLabel {
                                anchors.centerIn: parent
                                text: root.zh ? "执行移调" : "Transpose"
                                color: "#FFFFFF"
                                font: ui.theme.bodyBoldFont
                            }

                            MouseArea {
                                id: trApplyMa
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: gm.applyIntervalTranspose(intervalField.text, clefRangeField.text, root.selectedStaffIndex, root.transposeKeysChecked)
                            }
                        }
                    }

                    Flow {
                        Layout.fillWidth: true
                        spacing: 5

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
                                id: presetBtn
                                required property var modelData
                                implicitWidth: presetLbl.implicitWidth + 14
                                height: 24
                                radius: 4
                                color: presetMa.containsMouse ? ui.theme.buttonColor : root.fieldBg
                                border.width: 1
                                border.color: root.lineCol

                                StyledTextLabel {
                                    id: presetLbl
                                    anchors.centerIn: parent
                                    text: root.zh ? presetBtn.modelData.zh : presetBtn.modelData.en
                                    color: root.textPrimary
                                    font.pixelSize: 11
                                }

                                MouseArea {
                                    id: presetMa
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: {
                                        intervalField.text = presetBtn.modelData.code
                                        gm.applyIntervalTranspose(presetBtn.modelData.code, clefRangeField.text, root.selectedStaffIndex, root.transposeKeysChecked)
                                    }
                                }
                            }
                        }
                    }
                }
            }

            // =================================================================
            // 4. Quick Bowing & Dynamic Markings (< 5ms in-memory C++)
            // =================================================================
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: markCol.implicitHeight + 18
                radius: 6
                color: root.cardBg
                border.width: 1
                border.color: root.lineCol

                ColumnLayout {
                    id: markCol
                    anchors.fill: parent
                    anchors.margins: 9
                    spacing: 7

                    RowLayout {
                        Layout.fillWidth: true
                        StyledTextLabel {
                            Layout.fillWidth: true
                            text: root.zh ? "快捷弓法与力度记号" : "Quick Markings & Dynamics"
                            color: root.textPrimary
                            font: ui.theme.bodyBoldFont
                            horizontalAlignment: Text.AlignLeft
                        }
                        StyledTextLabel {
                            text: root.zh ? ("写入 m." + gm.currentMeasure) : ("at m." + gm.currentMeasure)
                            color: root.textMuted
                            font.pixelSize: 10
                        }
                    }

                    Flow {
                        Layout.fillWidth: true
                        spacing: 5

                        Repeater {
                            model: ["pizz.", "arco", "div.", "unis.", "rit.", "a tempo", "con sord.", "sul G", "pp", "p", "mp", "mf", "f", "ff"]

                            delegate: Rectangle {
                                id: mkBtn
                                required property string modelData
                                implicitWidth: Math.max(34, mkLbl.implicitWidth + 14)
                                height: 24
                                radius: 4
                                color: mkMa.containsMouse ? root.accentCol : root.fieldBg
                                border.width: 1
                                border.color: mkMa.containsMouse ? root.accentCol : root.lineCol

                                StyledTextLabel {
                                    id: mkLbl
                                    anchors.centerIn: parent
                                    text: mkBtn.modelData
                                    color: mkMa.containsMouse ? "#FFFFFF" : root.textPrimary
                                    font.italic: true
                                    font.pixelSize: 11
                                }

                                MouseArea {
                                    id: mkMa
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: gm.insertQuickMarking(mkBtn.modelData)
                                }
                            }
                        }
                    }
                }
            }

            // =================================================================
            // 5. Rehearsal Marks Quick Jump (Live Score* DOM)
            // =================================================================
            Rectangle {
                visible: gm.rehearsalMarks.length > 0
                Layout.fillWidth: true
                implicitHeight: rmCol.implicitHeight + 16
                radius: 6
                color: root.cardBg
                border.width: 1
                border.color: root.lineCol

                ColumnLayout {
                    id: rmCol
                    anchors.fill: parent
                    anchors.margins: 9
                    spacing: 6

                    StyledTextLabel {
                        Layout.fillWidth: true
                        text: root.zh ? "排练号快跳" : "Rehearsal Marks"
                        color: root.textPrimary
                        font: ui.theme.bodyBoldFont
                        horizontalAlignment: Text.AlignLeft
                    }

                    Flow {
                        Layout.fillWidth: true
                        spacing: 5

                        Repeater {
                            model: gm.rehearsalMarks

                            delegate: Rectangle {
                                id: rmBadge
                                required property var modelData
                                implicitWidth: Math.max(30, rmLbl.implicitWidth + 12)
                                height: 24
                                radius: 3
                                color: rmMa.containsMouse ? root.accentCol : root.fieldBg
                                border.width: 1
                                border.color: rmMa.containsMouse ? root.accentCol : root.textMuted

                                StyledTextLabel {
                                    id: rmLbl
                                    anchors.centerIn: parent
                                    text: rmBadge.modelData.label + " (m." + rmBadge.modelData.measure + ")"
                                    color: rmMa.containsMouse ? "#FFFFFF" : root.textPrimary
                                    font.pixelSize: 11
                                    font.bold: true
                                }

                                MouseArea {
                                    id: rmMa
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: gm.jumpToMeasure(rmBadge.modelData.position, 0, true)
                                }
                            }
                        }
                    }
                }
            }

            // =================================================================
            // 6. Native Rust Theory Validator (< 5ms)
            // =================================================================
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: rustCol.implicitHeight + 18
                radius: 6
                color: root.cardBg
                border.width: 1
                border.color: root.lineCol

                ColumnLayout {
                    id: rustCol
                    anchors.fill: parent
                    anchors.margins: 9
                    spacing: 7

                    RowLayout {
                        Layout.fillWidth: true
                        StyledTextLabel {
                            Layout.fillWidth: true
                            text: root.zh ? "Rust 乐理引擎实时校验" : "Rust Theory Validator"
                            color: root.textPrimary
                            font: ui.theme.bodyBoldFont
                            horizontalAlignment: Text.AlignLeft
                        }

                        Rectangle {
                            implicitWidth: 74
                            height: 24
                            radius: 4
                            color: rustMa.containsMouse ? ui.theme.buttonColor : root.fieldBg
                            border.width: 1
                            border.color: root.accentCol

                            StyledTextLabel {
                                anchors.centerIn: parent
                                text: gm.rustValidating ? "…" : (root.zh ? "立即校验" : "Validate")
                                color: root.textPrimary
                                font.pixelSize: 11
                                font.bold: true
                            }

                            MouseArea {
                                id: rustMa
                                anchors.fill: parent
                                hoverEnabled: true
                                enabled: !gm.rustValidating
                                cursorShape: Qt.PointingHandCursor
                                onClicked: gm.runRustTheoryCheck()
                            }
                        }
                    }

                    StyledTextLabel {
                        visible: gm.validationSummary.length > 0
                        Layout.fillWidth: true
                        text: gm.validationSummary
                        color: gm.validationPassed ? "#4AD68A" : "#F27979"
                        font.pixelSize: 11
                        horizontalAlignment: Text.AlignLeft
                        wrapMode: Text.WordWrap
                    }

                    Repeater {
                        model: gm.validationIssues

                        delegate: Rectangle {
                            id: issueRow
                            required property var modelData
                            Layout.fillWidth: true
                            implicitHeight: issLbl.implicitHeight + 8
                            radius: 4
                            color: issMa.containsMouse ? ui.theme.buttonColor : root.fieldBg
                            border.width: 1
                            border.color: issueRow.modelData.severity === "error" ? "#D64545" : root.lineCol

                            StyledTextLabel {
                                id: issLbl
                                anchors.fill: parent
                                anchors.margins: 4
                                text: "m." + issueRow.modelData.measure + " · " + issueRow.modelData.message
                                font.pixelSize: 11
                                horizontalAlignment: Text.AlignLeft
                                wrapMode: Text.WordWrap
                            }

                            MouseArea {
                                id: issMa
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                enabled: issueRow.modelData.canLocate && !gm.isNoteInput
                                onClicked: gm.jumpToMeasure(issueRow.modelData.position, issueRow.modelData.staffIndex, true)
                            }
                        }
                    }
                }
            }
        }
    }
}
