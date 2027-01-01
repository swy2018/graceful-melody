/*
 * SPDX-License-Identifier: GPL-3.0-only
 * LEGACY / DEPRECATED: Not compiled into GracefulMelody v0.5.0+
 * (superseded by GracefulMelodyCentralHost.qml single-workspace architecture).
 * Retained intact in source tree for historical reference only.
 * 丝竹雅韵 (Graceful Melody) — Native QML Top-Level Workshop Page (musescore://studio)
 * Houses: Offline OMR Digitizer, Score Split/Merge, Staff<->Jianpu, Orchestral Dictionary, About & GitHub Updater.
 */

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls as QQC
import QtQuick.Layouts

import Muse.Ui
import Muse.UiComponents
import Muse.Dock
import MuseScore.AppShell

DockPage {
    id: root

    objectName: "GracefulMelodyStudio"
    uri: "musescore://studio"

    required property NavigationSection topToolbarKeyNavSec

    property int activeTab: 0
    property string omrFilePath: ""
    property string omrEngine: "auto"
    property string splitFilePath: ""
    property var mergeFiles: []
    property string updateChannel: "stable"
    property string dictFilter: ""

    GracefulMelodyController {
        id: gm
        Component.onCompleted: gm.init()
    }

    readonly property bool zh: gm.isZhLang
    readonly property color bgPrimary: ui.theme.backgroundPrimaryColor
    readonly property color bgCard: ui.theme.backgroundSecondaryColor
    readonly property color bgField: ui.theme.textFieldColor
    readonly property color lineCol: ui.theme.strokeColor
    readonly property color accentCol: ui.theme.accentColor
    readonly property color textPrimary: gm.isDarkMode ? "#F4F2EC" : "#1B1A18"
    readonly property color textMuted: gm.isDarkMode ? "#B6BDC8" : "#565149"

    central: Rectangle {
        color: root.bgPrimary

        RowLayout {
            anchors.fill: parent
            spacing: 0

            // =================================================================
            // Left Commercial Vertical Rail
            // =================================================================
            Rectangle {
                Layout.preferredWidth: 210
                Layout.fillHeight: true
                color: root.bgCard
                border.width: 0

                Rectangle {
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.bottom: parent.bottom
                    width: 1
                    color: root.lineCol
                }

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 14
                    spacing: 8

                    // Brand Identity Header
                    RowLayout {
                        Layout.fillWidth: true
                        Layout.bottomMargin: 10
                        spacing: 10

                        Image {
                            source: "qrc:/GracefulMelody/app_logo.png"
                            Layout.preferredWidth: 38
                            Layout.preferredHeight: 38
                            fillMode: Image.PreserveAspectFit
                            smooth: true
                        }

                        ColumnLayout {
                            spacing: 2
                            StyledTextLabel {
                                text: root.zh ? "丝竹雅韵" : "Graceful Melody"
                                font: ui.theme.largeBodyBoldFont
                                horizontalAlignment: Text.AlignLeft
                            }
                            StyledTextLabel {
                                text: "v" + gm.appVersion + " · Native C++"
                                color: root.textMuted
                                font.pixelSize: 11
                                horizontalAlignment: Text.AlignLeft
                            }
                        }
                    }

                    Repeater {
                        model: [
                            { idx: 0, zh: "OMR 离线识谱", en: "Offline OMR Scan" },
                            { idx: 1, zh: "总谱拆合工具", en: "Split & Merge Score" },
                            { idx: 2, zh: "五线谱 ↔ 简谱", en: "Staff ↔ Jianpu" },
                            { idx: 3, zh: "多国乐理符号库", en: "Orchestral Dictionary" },
                            { idx: 4, zh: "关于与仓库更新", en: "About & Updates" }
                        ]

                        delegate: Rectangle {
                            id: railItem
                            required property var modelData
                            readonly property bool active: root.activeTab === modelData.idx

                            Layout.fillWidth: true
                            height: 36
                            radius: 6
                            color: active ? root.accentCol : (railMa.containsMouse ? ui.theme.buttonColor : "transparent")

                            StyledTextLabel {
                                anchors.verticalCenter: parent.verticalCenter
                                anchors.left: parent.left
                                anchors.leftMargin: 12
                                text: root.zh ? railItem.modelData.zh : railItem.modelData.en
                                color: railItem.active ? "#FFFFFF" : root.textPrimary
                                font: railItem.active ? ui.theme.bodyBoldFont : ui.theme.bodyFont
                            }

                            MouseArea {
                                id: railMa
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: root.activeTab = railItem.modelData.idx
                            }
                        }
                    }

                    Item { Layout.fillHeight: true }

                    // Quick Theme & Language toggles
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 6

                        Rectangle {
                            Layout.fillWidth: true
                            height: 30
                            radius: 5
                            color: thMa.containsMouse ? ui.theme.buttonColor : root.bgField
                            border.width: 1
                            border.color: root.lineCol
                            StyledTextLabel {
                                anchors.centerIn: parent
                                text: gm.isDarkMode ? (root.zh ? "切换暖纸" : "Light") : (root.zh ? "切换暗夜" : "Dark")
                                font.pixelSize: 11
                            }
                            MouseArea {
                                id: thMa
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: gm.toggleTheme()
                            }
                        }

                        Rectangle {
                            Layout.fillWidth: true
                            height: 30
                            radius: 5
                            color: lnMa.containsMouse ? ui.theme.buttonColor : root.bgField
                            border.width: 1
                            border.color: root.lineCol
                            StyledTextLabel {
                                anchors.centerIn: parent
                                text: root.zh ? "中 / EN" : "EN / 中"
                                font.pixelSize: 11
                            }
                            MouseArea {
                                id: lnMa
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: gm.toggleLanguage()
                            }
                        }
                    }
                }
            }

            // =================================================================
            // Right Main Workspace Area
            // =================================================================
            Item {
                Layout.fillWidth: true
                Layout.fillHeight: true

                // Busy / Status Banner at top when sidecar active
                Rectangle {
                    id: statusStrip
                    anchors.top: parent.top
                    anchors.left: parent.left
                    anchors.right: parent.right
                    height: (gm.sidecarBusy || gm.sidecarMessage.length > 0 || gm.sidecarError.length > 0) ? 38 : 0
                    visible: height > 0
                    color: gm.sidecarError.length > 0 ? "#5E2129" : root.bgCard

                    RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: 20
                        anchors.rightMargin: 20
                        spacing: 10

                        QQC.BusyIndicator {
                            running: gm.sidecarBusy
                            visible: gm.sidecarBusy
                            Layout.preferredWidth: 20
                            Layout.preferredHeight: 20
                        }

                        StyledTextLabel {
                            Layout.fillWidth: true
                            text: gm.sidecarError.length > 0 ? gm.sidecarError : gm.sidecarMessage
                            color: gm.sidecarError.length > 0 ? "#FFD7DC" : root.textPrimary
                            horizontalAlignment: Text.AlignLeft
                            elide: Text.ElideRight
                        }
                    }
                }

                StackLayout {
                    anchors.top: statusStrip.bottom
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.bottom: parent.bottom
                    anchors.margins: 24
                    currentIndex: root.activeTab

                    // =========================================================
                    // TAB 0: Offline OMR Digitizer
                    // =========================================================
                    Flickable {
                        contentWidth: width
                        contentHeight: omrCol.implicitHeight + 24
                        clip: true

                        ColumnLayout {
                            id: omrCol
                            width: Math.min(parent.width, 820)
                            spacing: 16

                            StyledTextLabel {
                                text: root.zh ? "印刷 / 手写 / 简谱离线 OMR 电子化" : "Offline Printed, Handwritten & Jianpu OMR"
                                font: ui.theme.headerBoldFont
                                horizontalAlignment: Text.AlignLeft
                            }
                            StyledTextLabel {
                                text: root.zh
                                      ? "全部识别均在本机离线完成，不上传私人乐谱。识别结果自动载入 60fps 乐谱精修画布，支持立即移调、换谱号、撤销重做与管弦乐播放。"
                                      : "100% offline recognition. Output opens immediately in the 60fps C++ engraving canvas."
                                color: root.textMuted
                                wrapMode: Text.WordWrap
                                Layout.fillWidth: true
                                horizontalAlignment: Text.AlignLeft
                            }

                            Rectangle {
                                Layout.fillWidth: true
                                implicitHeight: omrCardCol.implicitHeight + 28
                                radius: 8
                                color: root.bgCard
                                border.width: 1
                                border.color: root.lineCol

                                ColumnLayout {
                                    id: omrCardCol
                                    anchors.fill: parent
                                    anchors.margins: 14
                                    spacing: 12

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 8
                                        QQC.TextField {
                                            Layout.fillWidth: true
                                            readOnly: true
                                            text: root.omrFilePath
                                            placeholderText: root.zh ? "请选择待识别的 PDF / PNG / JPG 扫描乐谱…" : "Select PDF / PNG / JPG score…"
                                            color: root.textPrimary
                                            placeholderTextColor: root.textMuted
                                            background: Rectangle { color: root.bgField; radius: 5; border.width: 1; border.color: root.lineCol }
                                        }
                                        Rectangle {
                                            implicitWidth: 112
                                            height: 34
                                            radius: 5
                                            color: pickOmrMa.containsMouse ? ui.theme.buttonColor : root.bgField
                                            border.width: 1
                                            border.color: root.lineCol
                                            StyledTextLabel { anchors.centerIn: parent; text: root.zh ? "选择乐谱文件" : "Browse…" }
                                            MouseArea {
                                                id: pickOmrMa
                                                anchors.fill: parent
                                                hoverEnabled: true
                                                cursorShape: Qt.PointingHandCursor
                                                onClicked: {
                                                    var p = gm.pickLocalFile(root.zh ? "选择 PDF 或扫描图片" : "Select Score File", "Score Scans (*.pdf *.png *.jpg *.jpeg *.tif *.tiff)")
                                                    if (p.length > 0) root.omrFilePath = p
                                                }
                                            }
                                        }
                                    }

                                    // Engine pills
                                    Flow {
                                        Layout.fillWidth: true
                                        spacing: 8
                                        Repeater {
                                            model: [
                                                { id: "auto", zh: "自动双引擎融合 (推荐)", en: "Auto Dual-Engine" },
                                                { id: "homr", zh: "HOMR 深度学习 ONNX", en: "HOMR ONNX" },
                                                { id: "audiveris", zh: "Audiveris 5.11 印刷精扫", en: "Audiveris 5.11" },
                                                { id: "handwritten_tier3", zh: "手写交响专精 LoRA", en: "Handwritten LoRA" },
                                                { id: "jianpu_omr", zh: "简谱拍照识谱", en: "Jianpu Photo OMR" }
                                            ]
                                            delegate: Rectangle {
                                                id: engChip
                                                required property var modelData
                                                readonly property bool active: root.omrEngine === modelData.id
                                                implicitWidth: engLbl.implicitWidth + 20
                                                height: 30
                                                radius: 5
                                                color: active ? root.accentCol : (engMa.containsMouse ? ui.theme.buttonColor : root.bgField)
                                                border.width: 1
                                                border.color: active ? root.accentCol : root.lineCol
                                                StyledTextLabel {
                                                    id: engLbl
                                                    anchors.centerIn: parent
                                                    text: root.zh ? engChip.modelData.zh : engChip.modelData.en
                                                    color: engChip.active ? "#FFFFFF" : root.textPrimary
                                                }
                                                MouseArea {
                                                    id: engMa
                                                    anchors.fill: parent
                                                    hoverEnabled: true
                                                    cursorShape: Qt.PointingHandCursor
                                                    onClicked: root.omrEngine = engChip.modelData.id
                                                }
                                            }
                                        }
                                    }

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 14

                                        StyledTextLabel { text: root.zh ? "页码范围:" : "Pages:" }
                                        QQC.TextField {
                                            id: omrPagesField
                                            Layout.preferredWidth: 110
                                            text: "1"
                                            color: root.textPrimary
                                            background: Rectangle { color: root.bgField; radius: 4; border.width: 1; border.color: root.lineCol }
                                        }
                                        CheckBox {
                                            id: cleanPencilCheck
                                            text: root.zh ? "自动淡化铅笔弓法批注" : "Clean pencil annotations"
                                            checked: true
                                            onClicked: checked = !checked
                                        }
                                        CheckBox {
                                            id: singlePartCheck
                                            text: root.zh ? "强制单声部分谱模式" : "Force single-part"
                                            checked: false
                                            onClicked: checked = !checked
                                        }
                                    }

                                    RowLayout {
                                        Layout.fillWidth: true
                                        Rectangle {
                                            implicitWidth: 196
                                            height: 38
                                            radius: 6
                                            opacity: gm.sidecarBusy ? 0.5 : 1.0
                                            color: runOmrMa.containsMouse ? Qt.lighter(root.accentCol, 1.12) : root.accentCol
                                            StyledTextLabel {
                                                anchors.centerIn: parent
                                                text: gm.sidecarBusy ? (root.zh ? "正在识别中…" : "Scanning…") : (root.zh ? "开始离线识别并载入画布" : "Run Offline OMR")
                                                color: "#FFFFFF"
                                                font: ui.theme.bodyBoldFont
                                            }
                                            MouseArea {
                                                id: runOmrMa
                                                anchors.fill: parent
                                                hoverEnabled: true
                                                enabled: !gm.sidecarBusy
                                                cursorShape: Qt.PointingHandCursor
                                                onClicked: gm.runOmrScan(root.omrFilePath, root.omrEngine, omrPagesField.text, cleanPencilCheck.checked, singlePartCheck.checked)
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }

                    // =========================================================
                    // TAB 1: Score Split & Merge
                    // =========================================================
                    Flickable {
                        contentWidth: width
                        contentHeight: smCol.implicitHeight + 24
                        clip: true

                        ColumnLayout {
                            id: smCol
                            width: Math.min(parent.width, 860)
                            spacing: 16

                            StyledTextLabel {
                                text: root.zh ? "交响总谱拆分谱 / 分谱合总谱" : "Orchestral Full Score Split & Merge"
                                font: ui.theme.headerBoldFont
                                horizontalAlignment: Text.AlignLeft
                            }

                            // Split Card
                            Rectangle {
                                Layout.fillWidth: true
                                implicitHeight: spCol.implicitHeight + 28
                                radius: 8
                                color: root.bgCard
                                border.width: 1
                                border.color: root.lineCol

                                ColumnLayout {
                                    id: spCol
                                    anchors.fill: parent
                                    anchors.margins: 14
                                    spacing: 10

                                    StyledTextLabel { text: root.zh ? "1. 总谱拆分谱（自动保留排练号、速度变拍与智能合并多小节休止符）" : "1. Split Full Score into Parts"; font: ui.theme.largeBodyBoldFont; horizontalAlignment: Text.AlignLeft }

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 12
                                        CheckBox { id: divisiCheck; text: root.zh ? "拆分 div. 双声部" : "Split divisi voices"; onClicked: checked = !checked }
                                        CheckBox { id: mrestCheck; text: root.zh ? "自动合并多小节休止符" : "Auto multi-measure rests"; checked: true; onClicked: checked = !checked }
                                    }

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 10
                                        Rectangle {
                                            implicitWidth: 184
                                            height: 34
                                            radius: 5
                                            color: spCurMa.containsMouse ? Qt.lighter(root.accentCol, 1.12) : root.accentCol
                                            StyledTextLabel { anchors.centerIn: parent; text: root.zh ? "直接拆分当前打开的总谱" : "Split Current Open Score"; color: "#FFFFFF"; font: ui.theme.bodyBoldFont }
                                            MouseArea {
                                                id: spCurMa
                                                anchors.fill: parent
                                                hoverEnabled: true
                                                enabled: !gm.sidecarBusy
                                                cursorShape: Qt.PointingHandCursor
                                                onClicked: gm.runSplitCurrentScore(divisiCheck.checked, mrestCheck.checked)
                                            }
                                        }
                                        Rectangle {
                                            implicitWidth: 164
                                            height: 34
                                            radius: 5
                                            color: spFileMa.containsMouse ? ui.theme.buttonColor : root.bgField
                                            border.width: 1
                                            border.color: root.lineCol
                                            StyledTextLabel { anchors.centerIn: parent; text: root.zh ? "选择外部总谱拆分…" : "Pick Score File…" }
                                            MouseArea {
                                                id: spFileMa
                                                anchors.fill: parent
                                                hoverEnabled: true
                                                enabled: !gm.sidecarBusy
                                                cursorShape: Qt.PointingHandCursor
                                                onClicked: {
                                                    var p = gm.pickLocalFile(root.zh ? "选择总谱文件" : "Select Full Score", "Scores (*.musicxml *.xml *.mxl *.mscz)")
                                                    if (p.length > 0) gm.runSplitScore(p, divisiCheck.checked, mrestCheck.checked)
                                                }
                                            }
                                        }
                                    }

                                    // Split Output Parts List
                                    Repeater {
                                        model: gm.splitPartItems
                                        delegate: Rectangle {
                                            id: spRow
                                            required property var modelData
                                            Layout.fillWidth: true
                                            height: 38
                                            radius: 5
                                            color: root.bgField
                                            border.width: 1
                                            border.color: root.lineCol

                                            RowLayout {
                                                anchors.fill: parent
                                                anchors.leftMargin: 12
                                                anchors.rightMargin: 10
                                                StyledTextLabel {
                                                    Layout.fillWidth: true
                                                    text: spRow.modelData.partName + "  (" + spRow.modelData.measureCount + " bars)"
                                                    horizontalAlignment: Text.AlignLeft
                                                    font: ui.theme.bodyBoldFont
                                                }
                                                Rectangle {
                                                    implicitWidth: 96
                                                    height: 26
                                                    radius: 4
                                                    color: openPartMa.containsMouse ? Qt.lighter(root.accentCol, 1.1) : root.accentCol
                                                    StyledTextLabel { anchors.centerIn: parent; text: root.zh ? "在画布打开" : "Open"; color: "#FFFFFF"; font.pixelSize: 11 }
                                                    MouseArea {
                                                        id: openPartMa
                                                        anchors.fill: parent
                                                        hoverEnabled: true
                                                        cursorShape: Qt.PointingHandCursor
                                                        onClicked: gm.openScoreFile(spRow.modelData.localPath)
                                                    }
                                                }
                                                Rectangle {
                                                    implicitWidth: 72
                                                    height: 26
                                                    radius: 4
                                                    color: revMa.containsMouse ? ui.theme.buttonColor : root.bgCard
                                                    border.width: 1
                                                    border.color: root.lineCol
                                                    StyledTextLabel { anchors.centerIn: parent; text: root.zh ? "定位文件" : "Reveal"; font.pixelSize: 11 }
                                                    MouseArea {
                                                        id: revMa
                                                        anchors.fill: parent
                                                        hoverEnabled: true
                                                        cursorShape: Qt.PointingHandCursor
                                                        onClicked: gm.revealFileInExplorer(spRow.modelData.localPath)
                                                    }
                                                }
                                            }
                                        }
                                    }
                                }
                            }

                            // Merge Card
                            Rectangle {
                                Layout.fillWidth: true
                                implicitHeight: mgCol.implicitHeight + 28
                                radius: 8
                                color: root.bgCard
                                border.width: 1
                                border.color: root.lineCol

                                ColumnLayout {
                                    id: mgCol
                                    anchors.fill: parent
                                    anchors.margins: 14
                                    spacing: 10

                                    StyledTextLabel { text: root.zh ? "2. 分谱合总谱（严格小节对齐 + 交响乐团标准声部排序）" : "2. Merge Parts into Full Score"; font: ui.theme.largeBodyBoldFont; horizontalAlignment: Text.AlignLeft }

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 8
                                        QQC.TextField {
                                            id: mergeTitleField
                                            Layout.fillWidth: true
                                            text: root.zh ? "交响合谱总谱" : "Merged Full Score"
                                            color: root.textPrimary
                                            background: Rectangle { color: root.bgField; radius: 5; border.width: 1; border.color: root.lineCol }
                                        }
                                        CheckBox { id: orchSortCheck; text: root.zh ? "标准交响声部排序" : "Orchestral sort"; checked: true; onClicked: checked = !checked }
                                    }

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 10
                                        Rectangle {
                                            implicitWidth: 168
                                            height: 34
                                            radius: 5
                                            color: pickMgMa.containsMouse ? ui.theme.buttonColor : root.bgField
                                            border.width: 1
                                            border.color: root.lineCol
                                            StyledTextLabel { anchors.centerIn: parent; text: root.zh ? ("选择多份分谱 (" + root.mergeFiles.length + ")") : ("Select Parts (" + root.mergeFiles.length + ")") }
                                            MouseArea {
                                                id: pickMgMa
                                                anchors.fill: parent
                                                hoverEnabled: true
                                                cursorShape: Qt.PointingHandCursor
                                                onClicked: {
                                                    var files = gm.pickLocalFiles(root.zh ? "选择多份分谱文件" : "Select Part Files", "Scores (*.musicxml *.xml *.mxl)")
                                                    if (files.length > 0) root.mergeFiles = files
                                                }
                                            }
                                        }
                                        Rectangle {
                                            implicitWidth: 176
                                            height: 34
                                            radius: 5
                                            opacity: root.mergeFiles.length >= 2 && !gm.sidecarBusy ? 1.0 : 0.45
                                            color: runMgMa.containsMouse ? Qt.lighter(root.accentCol, 1.12) : root.accentCol
                                            StyledTextLabel { anchors.centerIn: parent; text: root.zh ? "合并并载入总谱画布" : "Merge & Open"; color: "#FFFFFF"; font: ui.theme.bodyBoldFont }
                                            MouseArea {
                                                id: runMgMa
                                                anchors.fill: parent
                                                hoverEnabled: true
                                                enabled: root.mergeFiles.length >= 2 && !gm.sidecarBusy
                                                cursorShape: Qt.PointingHandCursor
                                                onClicked: gm.runMergeParts(root.mergeFiles, mergeTitleField.text, orchSortCheck.checked)
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }

                    // =========================================================
                    // TAB 2: Staff <-> Jianpu Bidirectional Engine
                    // =========================================================
                    Flickable {
                        contentWidth: width
                        contentHeight: jpCol.implicitHeight + 24
                        clip: true

                        ColumnLayout {
                            id: jpCol
                            width: Math.min(parent.width, 860)
                            spacing: 16

                            StyledTextLabel { text: root.zh ? "五线谱 ↔ 简谱双向转换引擎" : "Staff ↔ Jianpu Bidirectional Converter"; font: ui.theme.headerBoldFont; horizontalAlignment: Text.AlignLeft }

                            Rectangle {
                                Layout.fillWidth: true
                                implicitHeight: jpCard1.implicitHeight + 24
                                radius: 8
                                color: root.bgCard
                                border.width: 1
                                border.color: root.lineCol

                                ColumnLayout {
                                    id: jpCard1
                                    anchors.fill: parent
                                    anchors.margins: 12
                                    spacing: 10

                                    RowLayout {
                                        spacing: 10
                                        Rectangle {
                                            implicitWidth: 166; height: 34; radius: 5
                                            color: jpMovMa.containsMouse ? Qt.lighter(root.accentCol, 1.1) : root.accentCol
                                            StyledTextLabel { anchors.centerIn: parent; text: root.zh ? "当前乐谱 → 首调简谱" : "Current → Movable-Do"; color: "#FFFFFF"; font: ui.theme.bodyBoldFont }
                                            MouseArea { id: jpMovMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: gm.runJianpuFromCurrent("movable", 0) }
                                        }
                                        Rectangle {
                                            implicitWidth: 166; height: 34; radius: 5
                                            color: jpFixMa.containsMouse ? ui.theme.buttonColor : root.bgField
                                            border.width: 1; border.color: root.lineCol
                                            StyledTextLabel { anchors.centerIn: parent; text: root.zh ? "当前乐谱 → 固定调简谱" : "Current → Fixed-Do" }
                                            MouseArea { id: jpFixMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: gm.runJianpuFromCurrent("fixed", 0) }
                                        }
                                    }

                                    Image {
                                        visible: gm.jianpuPreviewPath.length > 0
                                        source: gm.jianpuPreviewPath
                                        Layout.fillWidth: true
                                        Layout.preferredHeight: 220
                                        fillMode: Image.PreserveAspectFit
                                    }

                                    QQC.TextArea {
                                        id: jianpuInputArea
                                        Layout.fillWidth: true
                                        Layout.preferredHeight: 110
                                        text: gm.jianpuText.length > 0 ? gm.jianpuText : "1=D 4/4\n| 3 2 1 7, | 6, 5, 6, 7, |"
                                        color: root.textPrimary
                                        background: Rectangle { color: root.bgField; radius: 5; border.width: 1; border.color: root.lineCol }
                                    }

                                    Rectangle {
                                        implicitWidth: 190; height: 34; radius: 5
                                        color: jpToScoreMa.containsMouse ? Qt.lighter(root.accentCol, 1.1) : root.accentCol
                                        StyledTextLabel { anchors.centerIn: parent; text: root.zh ? "将上方简谱转为五线谱并打开" : "Convert Jianpu → Staff Score"; color: "#FFFFFF"; font: ui.theme.bodyBoldFont }
                                        MouseArea { id: jpToScoreMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: gm.runJianpuToScore(jianpuInputArea.text, "Jianpu Conversion") }
                                    }
                                }
                            }
                        }
                    }

                    // =========================================================
                    // TAB 3: Multilingual Orchestral Markings Dictionary
                    // =========================================================
                    ColumnLayout {
                        spacing: 12

                        RowLayout {
                            Layout.fillWidth: true
                            StyledTextLabel {
                                Layout.fillWidth: true
                                text: root.zh ? "多国交响乐理符号对照库（点击即可直接写入当前小节）" : "Multilingual Orchestral Dictionary (Click to Insert)"
                                font: ui.theme.headerBoldFont
                                horizontalAlignment: Text.AlignLeft
                            }
                            QQC.TextField {
                                Layout.preferredWidth: 240
                                placeholderText: root.zh ? "搜索记号 / 中文释义 / 德法语…" : "Search terms…"
                                onTextEdited: root.dictFilter = text.trim().toLowerCase()
                                color: root.textPrimary
                                placeholderTextColor: root.textMuted
                                background: Rectangle { color: root.bgField; radius: 5; border.width: 1; border.color: root.lineCol }
                            }
                        }

                        ListView {
                            Layout.fillWidth: true
                            Layout.fillHeight: true
                            clip: true
                            spacing: 6
                            model: {
                                const query = root.dictFilter
                                if (!query.length) return gm.theoryTerms
                                return gm.theoryTerms.filter(function(row) {
                                    return [row.term, row.zh, row.en, row.aliases].some(function(value) {
                                        return String(value).toLowerCase().indexOf(query) >= 0
                                    })
                                })
                            }
                            onModelChanged: positionViewAtBeginning()

                            delegate: Rectangle {
                                id: termCard
                                required property var modelData
                                width: ListView.view.width
                                height: 52
                                radius: 6
                                color: root.bgCard
                                border.width: 1
                                border.color: root.lineCol

                                RowLayout {
                                    anchors.fill: parent
                                    anchors.leftMargin: 14
                                    anchors.rightMargin: 12
                                    spacing: 12

                                    StyledTextLabel {
                                        Layout.preferredWidth: 110
                                        text: termCard.modelData.term
                                        font.family: ui.theme.largeBodyBoldFont.family
                                        font.pixelSize: 14
                                        font.bold: true
                                        font.italic: true
                                        horizontalAlignment: Text.AlignLeft
                                    }
                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        spacing: 2
                                        StyledTextLabel {
                                            text: root.zh ? termCard.modelData.zh : termCard.modelData.en
                                            horizontalAlignment: Text.AlignLeft
                                        }
                                        StyledTextLabel {
                                            text: termCard.modelData.aliases
                                            color: root.textMuted
                                            font.pixelSize: 11
                                            horizontalAlignment: Text.AlignLeft
                                        }
                                    }
                                    Rectangle {
                                        implicitWidth: 96
                                        height: 28
                                        radius: 4
                                        color: insTermMa.containsMouse ? Qt.lighter(root.accentCol, 1.1) : root.accentCol
                                        StyledTextLabel { anchors.centerIn: parent; text: root.zh ? "写入当前小节" : "Insert"; color: "#FFFFFF"; font.pixelSize: 11 }
                                        MouseArea {
                                            id: insTermMa
                                            anchors.fill: parent
                                            hoverEnabled: true
                                            cursorShape: Qt.PointingHandCursor
                                            onClicked: {
                                                gm.insertQuickMarking(termCard.modelData.term)
                                                gm.navigateToNotation()
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }

                    // =========================================================
                    // TAB 4: About & Native Streaming GitHub Releases Updater
                    // =========================================================
                    Flickable {
                        contentWidth: width
                        contentHeight: aboutCol.implicitHeight + 24
                        clip: true

                        ColumnLayout {
                            id: aboutCol
                            width: Math.min(parent.width, 820)
                            spacing: 16

                            // Brand Hero Card
                            Rectangle {
                                Layout.fillWidth: true
                                implicitHeight: heroRow.implicitHeight + 32
                                radius: 8
                                color: root.bgCard
                                border.width: 1
                                border.color: root.lineCol

                                RowLayout {
                                    id: heroRow
                                    anchors.fill: parent
                                    anchors.margins: 16
                                    spacing: 18

                                    Image {
                                        source: "qrc:/GracefulMelody/app_logo.png"
                                        Layout.preferredWidth: 78
                                        Layout.preferredHeight: 78
                                        fillMode: Image.PreserveAspectFit
                                        smooth: true
                                    }

                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        spacing: 5

                                        StyledTextLabel {
                                            text: "丝竹雅韵 · Graceful Melody"
                                            font: ui.theme.headerBoldFont
                                            horizontalAlignment: Text.AlignLeft
                                        }
                                        StyledTextLabel {
                                            text: root.zh
                                                  ? "by 苏晚颜  ·  灵感源自《燕云十六声》丝竹雅韵"
                                                  : "by Su Wanyan  ·  Inspired by Where Winds Meet (丝竹雅韵)"
                                            color: root.textMuted
                                            horizontalAlignment: Text.AlignLeft
                                        }
                                        StyledTextLabel {
                                            text: root.zh
                                                  ? ("当前版本 v" + gm.appVersion + "  |  单进程 C++20/Qt6 原生融合版 (MuseScore 4.7.8 核心 + Rust 乐理引擎 + 离线 OMR)")
                                                  : ("Version v" + gm.appVersion + "  |  Single-Process Native C++20/Qt6 Fusion (MuseScore 4.7.8 + Rust + Offline OMR)")
                                            font.pixelSize: 12
                                            horizontalAlignment: Text.AlignLeft
                                        }
                                    }
                                }
                            }

                            // GitHub Releases Streaming Updater Card
                            Rectangle {
                                Layout.fillWidth: true
                                implicitHeight: updCol.implicitHeight + 28
                                radius: 8
                                color: root.bgCard
                                border.width: 1
                                border.color: root.lineCol

                                ColumnLayout {
                                    id: updCol
                                    anchors.fill: parent
                                    anchors.margins: 14
                                    spacing: 12

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 10
                                        StyledTextLabel {
                                            Layout.fillWidth: true
                                            text: root.zh ? "仓库更新通道 (GitHub · swy2018/graceful-melody)" : "GitHub Releases Updater (swy2018/graceful-melody)"
                                            font: ui.theme.largeBodyBoldFont
                                            horizontalAlignment: Text.AlignLeft
                                        }
                                        Rectangle {
                                            implicitWidth: 68; height: 28; radius: 4
                                            color: root.updateChannel === "stable" ? root.accentCol : root.bgField
                                            border.width: 1; border.color: root.lineCol
                                            StyledTextLabel { anchors.centerIn: parent; text: root.zh ? "正式版" : "Stable"; color: root.updateChannel === "stable" ? "#FFFFFF" : root.textPrimary; font.pixelSize: 11 }
                                            MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: root.updateChannel = "stable" }
                                        }
                                        Rectangle {
                                            implicitWidth: 68; height: 28; radius: 4
                                            color: root.updateChannel === "beta" ? root.accentCol : root.bgField
                                            border.width: 1; border.color: root.lineCol
                                            StyledTextLabel { anchors.centerIn: parent; text: root.zh ? "测试版" : "Beta"; color: root.updateChannel === "beta" ? "#FFFFFF" : root.textPrimary; font.pixelSize: 11 }
                                            MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: root.updateChannel = "beta" }
                                        }
                                        Rectangle {
                                            implicitWidth: 96; height: 28; radius: 4
                                            color: chkUpdMa.containsMouse ? ui.theme.buttonColor : root.bgField
                                            border.width: 1; border.color: root.accentCol
                                            StyledTextLabel { anchors.centerIn: parent; text: gm.checkingUpdate ? "…" : (root.zh ? "检查更新" : "Check Now"); font.pixelSize: 11; font.bold: true }
                                            MouseArea { id: chkUpdMa; anchors.fill: parent; hoverEnabled: true; enabled: !gm.checkingUpdate; cursorShape: Qt.PointingHandCursor; onClicked: gm.checkForUpdates(root.updateChannel) }
                                        }
                                        Rectangle {
                                            implicitWidth: 78; height: 28; radius: 4
                                            color: relWebMa.containsMouse ? ui.theme.buttonColor : root.bgField
                                            border.width: 1; border.color: root.lineCol
                                            StyledTextLabel { anchors.centerIn: parent; text: root.zh ? "发布页" : "Releases"; font.pixelSize: 11 }
                                            MouseArea { id: relWebMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: gm.openExternalUrl("https://github.com/swy2018/graceful-melody/releases") }
                                        }
                                    }

                                    // Update Status + Download Progress Bar
                                    StyledTextLabel {
                                        visible: gm.updateInfo.latestVersion !== undefined || gm.updateInfo.error !== undefined
                                        Layout.fillWidth: true
                                        text: gm.updateInfo.error
                                              ? ((root.zh ? "检查更新失败：" : "Update check failed: ") + gm.updateInfo.error)
                                              : (gm.updateInfo.updateAvailable
                                                 ? ((root.zh ? "发现新版本 " : "New version available: ") + gm.updateInfo.latestVersion + " (" + (gm.updateInfo.assetSize / 1048576.0).toFixed(1) + " MB)")
                                                 : (root.zh ? ("当前已是最新版本 (v" + gm.appVersion + ")") : ("Up to date (v" + gm.appVersion + ")")))
                                        color: gm.updateInfo.updateAvailable ? "#4AD68A" : root.textMuted
                                        horizontalAlignment: Text.AlignLeft
                                    }

                                    RowLayout {
                                        visible: gm.updateInfo.updateAvailable === true
                                        Layout.fillWidth: true
                                        spacing: 10

                                        Rectangle {
                                            implicitWidth: 168; height: 32; radius: 5
                                            visible: !gm.downloadingUpdate
                                            color: dlUpdMa.containsMouse ? Qt.lighter(root.accentCol, 1.1) : root.accentCol
                                            StyledTextLabel { anchors.centerIn: parent; text: root.zh ? "下载并校验安装包" : "Download & Install"; color: "#FFFFFF"; font: ui.theme.bodyBoldFont }
                                            MouseArea { id: dlUpdMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: gm.startUpdateDownload() }
                                        }

                                        QQC.ProgressBar {
                                            visible: gm.downloadingUpdate
                                            Layout.fillWidth: true
                                            from: 0; to: 100
                                            value: gm.downloadProgress.percent ? gm.downloadProgress.percent : 0
                                        }

                                        StyledTextLabel {
                                            visible: gm.downloadingUpdate
                                            text: (gm.downloadProgress.percent ? gm.downloadProgress.percent.toFixed(1) : "0.0") + "%  ·  "
                                                  + (gm.downloadProgress.downloadedMb ? gm.downloadProgress.downloadedMb.toFixed(1) : "0") + "/"
                                                  + (gm.downloadProgress.totalMb ? gm.downloadProgress.totalMb.toFixed(1) : "0") + " MB ("
                                                  + (gm.downloadProgress.speedMbps ? gm.downloadProgress.speedMbps.toFixed(1) : "0") + " MB/s)"
                                            font.pixelSize: 11
                                        }

                                        Rectangle {
                                            visible: gm.downloadingUpdate
                                            implicitWidth: 64; height: 28; radius: 4
                                            color: root.bgField
                                            border.width: 1; border.color: root.lineCol
                                            StyledTextLabel { anchors.centerIn: parent; text: root.zh ? "取消" : "Cancel"; font.pixelSize: 11 }
                                            MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: gm.cancelUpdateDownload() }
                                        }
                                    }
                                }
                            }

                            // Open Source License Card (GNU GPL v3.0)
                            Rectangle {
                                Layout.fillWidth: true
                                implicitHeight: licCol.implicitHeight + 24
                                radius: 8
                                color: root.bgCard
                                border.width: 1
                                border.color: root.lineCol

                                ColumnLayout {
                                    id: licCol
                                    anchors.fill: parent
                                    anchors.margins: 14
                                    spacing: 6
                                    StyledTextLabel { text: "GNU General Public License v3.0 (GPL-3.0)"; font: ui.theme.bodyBoldFont; color: root.accentCol; horizontalAlignment: Text.AlignLeft }
                                    StyledTextLabel {
                                        Layout.fillWidth: true
                                        wrapMode: Text.WordWrap
                                        horizontalAlignment: Text.AlignLeft
                                        color: root.textMuted
                                        text: root.zh
                                              ? "丝竹雅韵 (Graceful Melody) 基于 MuseScore Studio 4.7.8 源码深度融合构建，严格遵守 GNU GPL v3.0 开源协议发布。所有 OMR 识谱、总谱拆合、移调换谱号与 60fps 制谱精修均在本地单进程离线完成，不上传任何私人乐谱。"
                                              : "Graceful Melody is deeply fused from MuseScore Studio 4.7.8 source under GNU GPL v3.0. All OMR, split/merge, transposition, and 60fps engraving run 100% locally offline."
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
