/*
 * SPDX-License-Identifier: GPL-3.0-only
 * 丝竹雅韵 (Graceful Melody) v1.0.0 — Option A "Vienna Urtext & Seal Vermilion"
 * Cross-Platform (Windows + macOS Strict Parity) Single-Row 48px Tactile Conductor Title & Transport Bar:
 *   Left: Brand + Menu (Windows inline AppMenuBar / macOS compact Menu synced with native top PlatformMenuBar) + Tactile File & Undo Controls
 *   Center (Hero Transport Dock): Prominent Emerald Play/Pause Capsule + Studio Tools (Palettes / Parts / Mixer / Scan)
 *   Right: Document Pill + Hero Vermilion Export PDF + Theme + 10-Language Conservatory Selector + Windows Controls (hidden on macOS).
 */

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls as QQC
import QtQuick.Layouts
import QtQuick.Window

import Muse.Ui
import Muse.UiComponents
import MuseScore.AppShell

Rectangle {
    id: root

    property alias title: titleFallback.text
    property rect titleMoveAreaRect: Qt.rect(barRow.x + dragSpacer.x, barRow.y + dragSpacer.y, dragSpacer.width, dragSpacer.height)
    property int windowVisibility: Window.Windowed
    property var appWindow: null

    signal showWindowMinimizedRequested()
    signal toggleWindowMaximizedRequested()
    signal closeWindowRequested()

    implicitHeight: topBar.height
    height: implicitHeight
    color: root.barBg

    GracefulMelodyController {
        id: gm
        Component.onCompleted: gm.init()
    }

    readonly property bool isMac: Qt.platform.os === "osx"
    readonly property string lang: gm.langCode || (gm.isZhLang ? "zh_CN" : "en")
    readonly property bool zh: gm.isZhLang
    readonly property bool cjk: gm.isCjkLang !== undefined ? gm.isCjkLang : gm.isZhLang
    readonly property bool dark: gm.isDarkMode
    readonly property string uiFont: gm.uiFontFamily || ""

    function tr(zhText, enText) {
        if (typeof gm.trPair === "function") return gm.trPair(root.lang, zhText, enText)
        return root.zh ? zhText : enText
    }
    function trFmt(zhText, enText, args) {
        if (typeof gm.trFmt === "function") return gm.trFmt(root.lang, zhText, enText, args)
        var out = root.zh ? zhText : enText
        if (args && args.length) {
            for (var i = 0; i < args.length; ++i) out = out.replace("%" + (i + 1), String(args[i]))
        }
        return out
    }

    // Measure commands independently of compact/expanded state so resize transitions never oscillate.
    readonly property real menuInlineWidth: (!root.isMac && menuLoader.item) ? menuLoader.item.contentWidth : 0
    readonly property bool compactBrand: root.width < (root.cjk ? 1500 : 1660)
    readonly property real requiredWidth: Math.ceil(brandRow.implicitWidth + root.menuInlineWidth
        + fileRow.implicitWidth + undoRow.implicitWidth + transportDock.implicitWidth
        + docPillWidth + exportRow.implicitWidth + optionsRow.implicitWidth
        + (windowButtons.visible ? windowButtons.implicitWidth : 0)
        + barRow.spacing * 12 + 48 + 24)
    readonly property real docPillWidth: (gm.hasScore && !compactBrand) ? Math.min(156, scoreLbl.implicitWidth + 22) : 0
    readonly property bool compactMenus: root.isMac || compactBrand || root.menuInlineWidth <= 0 || width < requiredWidth

    // Option A: Vienna Urtext Light (default) & Obsidian Slate Dark — high-contrast tactile controls
    readonly property color barBg: dark ? "#1E2228" : "#F5F1E8"
    readonly property color barBorder: dark ? "#12151A" : "#DDD5C5"
    readonly property color divCol: dark ? "#38404D" : "#D4CBB9"
    readonly property color btnBg: dark ? "#2C323C" : "#FFFFFF"
    readonly property color btnHover: dark ? "#38404E" : "#EFE9DC"
    readonly property color btnBorder: dark ? "#434C5C" : "#CFC6B5"
    readonly property color pillBg: dark ? "#272C35" : "#ECE6D9"
    readonly property color dockBg: dark ? "#252A33" : "#EAE3D5"
    readonly property color dockBorder: dark ? "#3A4252" : "#CFC5B2"
    readonly property color accentBg: dark ? "#C84B5D" : "#9E2A3B"
    readonly property color accentHover: dark ? "#B53B4C" : "#872231"
    // Prominent solid Emerald Transport Play CTA (switches to high-contrast Crimson Pause while playing)
    readonly property color playBg: gm.isPlaying ? (dark ? "#D04B5E" : "#B83245") : (dark ? "#248C5E" : "#1D7A4F")
    readonly property color playHover: gm.isPlaying ? (dark ? "#BC3E50" : "#9E2839") : (dark ? "#2CA36E" : "#16643F")
    readonly property color playText: "#FFFFFF"
    readonly property color playBorder: gm.isPlaying ? (dark ? "#E66D7E" : "#9B2637") : (dark ? "#34A974" : "#16623E")
    readonly property color textMain: dark ? "#F4F6FA" : "#1B1815"
    readonly property color textMuted: dark ? "#C0C7D4" : "#4E4840"

    Text { id: titleFallback; visible: false; text: "丝竹雅韵 · Graceful Melody" }

    Rectangle {
        id: topBar
        anchors.top: parent.top
        anchors.left: parent.left
        anchors.right: parent.right
        height: root.isMac ? 42 : 48
        color: root.barBg
        Behavior on color { ColorAnimation { duration: 160; easing.type: Easing.OutCubic } }

        Rectangle {
            anchors.bottom: parent.bottom
            anchors.left: parent.left
            anchors.right: parent.right
            height: 1
            color: root.barBorder
        }

        RowLayout {
            id: barRow
            anchors.fill: parent
            anchors.leftMargin: 12
            anchors.rightMargin: root.isMac ? 10 : 0
            spacing: 6

            // 1. Brand Emblem + Title
            RowLayout {
                id: brandRow
                spacing: 7
                Layout.alignment: Qt.AlignVCenter

                Rectangle {
                    width: 28; height: 28; radius: 7
                    color: root.dark ? "#F7F3EA" : "transparent"
                    Image {
                        anchors.fill: parent
                        anchors.margins: root.dark ? 2 : 0
                        source: "qrc:/GracefulMelody/app_logo.png"
                        fillMode: Image.PreserveAspectFit
                        smooth: true
                    }
                }

                Text {
                    visible: root.width >= 1160 || root.cjk
                    text: root.tr("丝竹雅韵", "Graceful Melody")
                    font.family: root.uiFont
                    font.pixelSize: 15
                    font.bold: true
                    color: root.textMain
                }
            }

            Rectangle { width: 1; height: 20; color: root.divCol; Layout.leftMargin: 2; Layout.rightMargin: 1 }

            // 2. Unified Native Menu Bar (Windows/Linux inline AppMenuBar loaded dynamically so macOS never instantiates NavigableAppMenuModel)
            Loader {
                id: menuLoader
                objectName: "expandedCommands"
                active: !root.isMac
                visible: !root.isMac && !root.compactMenus
                source: !root.isMac ? "qrc:/qt/qml/MuseScore/AppShell/platform/AppMenuBar.qml" : ""
                Layout.alignment: Qt.AlignVCenter
                Layout.preferredWidth: visible ? Math.max(0, root.menuInlineWidth) : 0
                Layout.preferredHeight: 30
                onLoaded: {
                    if (item && root.appWindow) {
                        item.appWindow = root.appWindow
                    }
                }
                Connections {
                    target: root
                    function onAppWindowChanged() {
                        if (menuLoader.item) menuLoader.item.appWindow = root.appWindow
                    }
                }
            }

            Rectangle {
                id: compactMenuBtn
                visible: root.compactMenus
                implicitWidth: cmTxt.implicitWidth + 18; height: 30; radius: 7
                color: cmMa.containsMouse ? root.btnHover : root.btnBg
                border.width: compactMenuBtn.activeFocus ? 2 : 1
                border.color: compactMenuBtn.activeFocus ? root.accentBg : root.btnBorder
                activeFocusOnTab: visible
                Accessible.role: Accessible.Button
                Accessible.name: cmTxt.text
                Accessible.onPressAction: compactPopup.open()
                Keys.onSpacePressed: function(ev) { compactPopup.open(); ev.accepted = true }
                Keys.onReturnPressed: function(ev) { compactPopup.open(); ev.accepted = true }
                scale: cmMa.pressed ? 0.96 : 1.0
                Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }
                Behavior on color { ColorAnimation { duration: 130; easing.type: Easing.OutCubic } }

                Text {
                    id: cmTxt; anchors.centerIn: parent
                    text: root.tr("菜单 ▾", "Menu ▾")
                    font.family: root.uiFont; font.pixelSize: 12; font.bold: true
                    color: root.textMain
                }
                MouseArea { id: cmMa; objectName: "compactMenu"; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: compactPopup.open() }

                QQC.Menu {
                    id: compactPopup
                    y: compactMenuBtn.height + 3
                    width: 260

                    QQC.MenuItem { text: root.tr("纸谱 / 拍照识谱 (OMR 进谱)", "Paper / Photo OMR Intake"); font.family: root.uiFont; font.pixelSize: 13; onTriggered: gm.handleStudioMenuAction("gm-mode-intake") }
                    QQC.MenuItem { text: root.tr("实音 / 移调总谱切换 (Concert Pitch)", "Toggle Concert Pitch"); enabled: gm.hasScore; font.family: root.uiFont; font.pixelSize: 13; onTriggered: gm.toggleConcertPitch() }
                    QQC.MenuItem { text: root.tr("一键生成交响提示音 (Cue Notes)", "Generate Cue Notes"); enabled: gm.hasScore && gm.partsList.length >= 2 && !gm.sidecarBusy; font.family: root.uiFont; font.pixelSize: 13; onTriggered: gm.handleStudioMenuAction("gm-cue-generate") }
                    QQC.MenuSeparator {}
                    QQC.MenuItem { objectName: "menuNew"; text: root.tr("新建乐谱 (Ctrl+N)", "New Score (Ctrl+N)"); font.family: root.uiFont; font.pixelSize: 13; onTriggered: gm.triggerNewScore() }
                    QQC.MenuItem { objectName: "menuOpen"; text: root.tr("打开乐谱 (Ctrl+O)", "Open Score (Ctrl+O)"); font.family: root.uiFont; font.pixelSize: 13; onTriggered: gm.triggerOpenScore() }
                    QQC.MenuItem { objectName: "menuSave"; text: root.tr("保存乐谱 (Ctrl+S)", "Save Score (Ctrl+S)"); enabled: gm.hasScore; font.family: root.uiFont; font.pixelSize: 13; onTriggered: gm.triggerSaveScore() }
                    QQC.MenuItem { objectName: "menuExport"; text: root.tr("导出多格式…", "Export…"); enabled: gm.hasScore; font.family: root.uiFont; font.pixelSize: 13; onTriggered: gm.triggerExportScore() }
                    QQC.MenuSeparator {}
                    QQC.MenuItem {
                        objectName: "menuCompare"
                        visible: gm.omrComparePages.length > 0 && root.width < (root.cjk ? 1200 : 1260)
                        text: gm.showOmrCompare ? root.tr("收起原稿", "Hide scan") : root.tr("原稿对照", "Compare scan")
                        onTriggered: gm.showOmrCompare = !gm.showOmrCompare
                    }
                    QQC.MenuItem { objectName: "menuPalette"; text: root.tr("符号面板", "Palettes"); onTriggered: gm.triggerPalettes() }
                    QQC.MenuItem { objectName: "menuParts"; text: root.tr("分谱", "Parts"); enabled: gm.hasScore; onTriggered: gm.triggerPartsDialog() }
                    QQC.MenuItem { objectName: "menuMixer"; text: root.tr("混音", "Mixer"); onTriggered: gm.triggerMixer() }
                    QQC.MenuItem { objectName: "qaInspector"; text: root.tr("属性检查器面板", "Properties Inspector"); font.family: root.uiFont; font.pixelSize: 13; onTriggered: gm.triggerInspector() }
                    QQC.MenuItem { objectName: "zoomIn"; text: root.tr("放大画布 (+)", "Zoom In"); enabled: gm.hasScore; font.family: root.uiFont; font.pixelSize: 13; onTriggered: gm.triggerZoomIn() }
                    QQC.MenuItem { objectName: "zoomOut"; text: root.tr("缩小画布 (-)", "Zoom Out"); enabled: gm.hasScore; font.family: root.uiFont; font.pixelSize: 13; onTriggered: gm.triggerZoomOut() }
                    QQC.MenuItem { objectName: "zoomTwoPages"; text: root.tr("适应双页显示", "Fit Two Pages"); enabled: gm.hasScore; font.family: root.uiFont; font.pixelSize: 13; onTriggered: gm.triggerZoomTwoPages() }
                    QQC.MenuItem { objectName: "zoomReset"; text: root.tr("重置 100% 缩放", "Reset Zoom"); enabled: gm.hasScore; font.family: root.uiFont; font.pixelSize: 13; onTriggered: gm.triggerZoomReset() }
                    QQC.MenuItem { objectName: "toggleStudioPanelMenu"; text: gm.studioPanelVisible ? root.tr("收起右侧工具栏", "Hide Studio Panel") : root.tr("展开右侧工具栏", "Show Studio Panel"); font.family: root.uiFont; font.pixelSize: 13; onTriggered: gm.toggleStudioPanel() }
                    QQC.MenuSeparator {}
                    QQC.MenuItem { objectName: "menuExtensions"; text: root.tr("模型与扩展中心…", "Extension Center…"); font.family: root.uiFont; font.pixelSize: 13; onTriggered: gm.showExtensionsModal = true }
                    QQC.MenuItem { objectName: "menuAbout"; text: root.tr("关于丝竹雅韵与更新…", "About & Updates…"); font.family: root.uiFont; font.pixelSize: 13; onTriggered: gm.showAboutModal = true }
                }
            }

            Rectangle { width: 1; height: 18; color: root.divCol }

            // 3. Left-Anchored Tactile File Strip (always immediately reachable next to Menu)
            RowLayout {
                id: fileRow
                spacing: 4
                Layout.alignment: Qt.AlignVCenter

                Rectangle {
                    implicitWidth: openTxt.implicitWidth + 16; height: 30; radius: 7
                    color: openMa.containsMouse ? root.btnHover : root.btnBg
                    border.width: 1; border.color: root.btnBorder
                    scale: openMa.pressed ? 0.96 : 1.0
                    Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }
                    Behavior on color { ColorAnimation { duration: 130; easing.type: Easing.OutCubic } }
                    Text { id: openTxt; anchors.centerIn: parent; text: root.tr("打开", "Open"); font.family: root.uiFont; font.pixelSize: 12; font.weight: Font.Medium; color: root.textMain }
                    MouseArea { id: openMa; objectName: "openScore"; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: gm.triggerOpenScore() }
                    QQC.ToolTip.visible: openMa.containsMouse; QQC.ToolTip.delay: 500
                    QQC.ToolTip.text: root.tr("打开乐谱 (Ctrl+O) — 也支持直接拖入 PDF/图片识谱", "Open Score (Ctrl+O) — or drag PDF/Image to scan")
                }

                Rectangle {
                    id: recentBtn
                    implicitWidth: recTxt.implicitWidth + 16; height: 30; radius: 7
                    color: recMa.containsMouse ? root.btnHover : root.btnBg
                    border.width: 1; border.color: root.btnBorder
                    scale: recMa.pressed ? 0.96 : 1.0
                    Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }
                    Behavior on color { ColorAnimation { duration: 130; easing.type: Easing.OutCubic } }
                    Text { id: recTxt; anchors.centerIn: parent; text: root.tr("最近 ▾", "Recent ▾"); font.family: root.uiFont; font.pixelSize: 12; font.weight: Font.Medium; color: root.textMain }
                    MouseArea { id: recMa; objectName: "recentButton"; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: { gm.loadRecentScores(); recentMenu.open() } }

                    QQC.Menu {
                        id: recentMenu
                        y: recentBtn.height + 3
                        width: 280

                        Repeater {
                            model: gm.recentScores
                            delegate: QQC.MenuItem {
                                id: rmi
                                objectName: "recentEntry"
                                required property var modelData
                                text: rmi.modelData.name
                                font.family: root.uiFont; font.pixelSize: 13
                                onTriggered: gm.openScoreFile(rmi.modelData.path)
                            }
                        }

                        QQC.MenuItem {
                            objectName: "recentEmpty"
                            visible: gm.recentScores.length === 0
                            enabled: false
                            text: root.tr("暂无最近打开的乐谱", "No recent scores")
                            font.family: root.uiFont; font.pixelSize: 12
                        }

                        QQC.MenuSeparator {}

                        QQC.MenuItem {
                            objectName: "repairOpen"
                            enabled: !gm.sidecarBusy
                            text: root.tr("容错修复并打开残缺 MusicXML…", "Repair & Open Malformed MusicXML…")
                            font.family: root.uiFont; font.pixelSize: 12
                            onTriggered: {
                                var p = gm.pickLocalFile(root.tr("选择需要容错修复的 MusicXML 文件", "Select MusicXML to Repair"), "MusicXML (*.musicxml *.xml *.mxl)")
                                if (p.length > 0) gm.repairAndOpenXml(p)
                            }
                        }

                        QQC.MenuItem {
                            objectName: "recentClear"
                            visible: gm.recentScores.length > 0
                            text: root.tr("清空最近记录", "Clear Recent List")
                            font.family: root.uiFont; font.pixelSize: 12
                            onTriggered: gm.clearRecentScores()
                        }
                    }
                }

                Rectangle {
                    implicitWidth: saveTxt.implicitWidth + 16; height: 30; radius: 7
                    opacity: gm.hasScore ? 1.0 : 0.42
                    color: saveMa.containsMouse && gm.hasScore ? root.btnHover : root.btnBg
                    border.width: 1; border.color: root.btnBorder
                    scale: saveMa.pressed && gm.hasScore ? 0.96 : 1.0
                    Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }
                    Behavior on color { ColorAnimation { duration: 130; easing.type: Easing.OutCubic } }
                    Text { id: saveTxt; anchors.centerIn: parent; text: root.tr("保存", "Save"); font.family: root.uiFont; font.pixelSize: 12; font.weight: Font.Medium; color: root.textMain }
                    MouseArea { id: saveMa; objectName: "saveScore"; property bool modified: gm.scoreModified; anchors.fill: parent; hoverEnabled: true; enabled: gm.hasScore; cursorShape: Qt.PointingHandCursor; onClicked: gm.triggerSaveScore() }
                    Rectangle {
                        objectName: "modifiedDot"
                        visible: root.compactBrand && gm.scoreModified
                        anchors.right: parent.right; anchors.top: parent.top; anchors.margins: 3
                        width: 6; height: 6; radius: 3
                        color: root.accentBg
                        Accessible.name: root.tr("乐谱尚未保存", "Unsaved changes")
                    }
                    QQC.ToolTip.visible: saveMa.containsMouse; QQC.ToolTip.delay: 500
                    QQC.ToolTip.text: root.tr("保存乐谱 (Ctrl+S)", "Save Score (Ctrl+S)")
                }
            }

            // 4. Tactile Undo / Redo / History Strip
            RowLayout {
                id: undoRow
                spacing: 4
                Layout.alignment: Qt.AlignVCenter

                Rectangle {
                    implicitWidth: 30; height: 30; radius: 7
                    readonly property bool undoEnabled: gm.canUndo && !gm.sidecarBusy
                    opacity: undoEnabled ? 1.0 : 0.40
                    color: uMa.containsMouse && undoEnabled ? root.btnHover : root.btnBg
                    border.width: 1; border.color: root.btnBorder
                    scale: uMa.pressed && undoEnabled ? 0.94 : 1.0
                    Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }
                    Text { anchors.centerIn: parent; text: "↶"; font.family: root.uiFont; font.pixelSize: 15; font.bold: true; color: root.textMain }
                    MouseArea { id: uMa; objectName: "uMa"; anchors.fill: parent; hoverEnabled: true; enabled: parent.undoEnabled; cursorShape: Qt.PointingHandCursor; onClicked: gm.undo() }
                    QQC.ToolTip.visible: uMa.containsMouse; QQC.ToolTip.delay: 350
                    QQC.ToolTip.text: gm.undoActionName.length > 0 ? root.trFmt("撤销：%1 (Ctrl+Z)", "Undo: %1 (Ctrl+Z)", [gm.undoActionName]) : root.tr("撤销 (Ctrl+Z)", "Undo (Ctrl+Z)")
                }

                Rectangle {
                    implicitWidth: 30; height: 30; radius: 7
                    readonly property bool redoEnabled: gm.canRedo && !gm.sidecarBusy
                    opacity: redoEnabled ? 1.0 : 0.40
                    color: rMa.containsMouse && redoEnabled ? root.btnHover : root.btnBg
                    border.width: 1; border.color: root.btnBorder
                    scale: rMa.pressed && redoEnabled ? 0.94 : 1.0
                    Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }
                    Text { anchors.centerIn: parent; text: "↷"; font.family: root.uiFont; font.pixelSize: 15; font.bold: true; color: root.textMain }
                    MouseArea { id: rMa; objectName: "rMa"; anchors.fill: parent; hoverEnabled: true; enabled: parent.redoEnabled; cursorShape: Qt.PointingHandCursor; onClicked: gm.redo() }
                    QQC.ToolTip.visible: rMa.containsMouse; QQC.ToolTip.delay: 350
                    QQC.ToolTip.text: gm.redoActionName.length > 0 ? root.trFmt("重做：%1 (Ctrl+Y)", "Redo: %1 (Ctrl+Y)", [gm.redoActionName]) : root.tr("重做 (Ctrl+Y)", "Redo (Ctrl+Y)")
                }

                Rectangle {
                    implicitWidth: hTxt.implicitWidth + 16; height: 30; radius: 7
                    readonly property bool histOn: gm.studioPanelVisible && gm.activeMode === 0 && gm.showHistoryTab
                    color: histOn ? (root.dark ? "#47252D" : "#F6E6E8") : (hMa.containsMouse ? root.btnHover : root.btnBg)
                    border.width: 1; border.color: histOn ? (root.dark ? "#8E4452" : "#D49DA6") : root.btnBorder
                    scale: hMa.pressed ? 0.96 : 1.0
                    Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }
                    Text { id: hTxt; anchors.centerIn: parent; text: root.tr("历史", "History"); font.family: root.uiFont; font.pixelSize: 12; font.weight: parent.histOn ? Font.Bold : Font.Medium; color: parent.histOn ? (root.dark ? "#F5A3AE" : "#9E2A3B") : root.textMain }
                    MouseArea { id: hMa; objectName: "history"; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: gm.toggleHistoryPanel() }
                }
            }

            // 5. Left Draggable Window Move Area (pushes Transport Dock into the visual center!)
            Item {
                id: dragSpacer
                objectName: "windowGrip"
                Layout.fillWidth: true
                Layout.minimumWidth: 24
                Layout.fillHeight: true
            }

            // 6. CENTER HERO TRANSPORT DOCK — Unmistakable Play/Pause + Engraving Drawers
            Rectangle {
                id: transportDock
                implicitWidth: playRow.implicitWidth + 12
                height: root.isMac ? 32 : 36
                radius: root.isMac ? 16 : 18
                color: root.dockBg
                border.width: 1
                border.color: root.dockBorder
                Layout.alignment: Qt.AlignVCenter

                RowLayout {
                    id: playRow
                    anchors.centerIn: parent
                    spacing: 5

                    // Hero Solid Emerald Play / Crimson Pause Capsule
                    Rectangle {
                        implicitWidth: Math.max(root.isMac ? 84 : 90, playTxt.implicitWidth + (root.isMac ? 24 : 28))
                        height: root.isMac ? 26 : 30
                        radius: root.isMac ? 13 : 15
                        opacity: gm.hasScore ? 1.0 : 0.45
                        color: playMa.containsMouse && gm.hasScore ? root.playHover : root.playBg
                        border.width: 1; border.color: root.playBorder
                        scale: playMa.pressed && gm.hasScore ? 0.95 : 1.0
                        Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }
                        Behavior on color { ColorAnimation { duration: 130; easing.type: Easing.OutCubic } }
                        Text {
                            id: playTxt
                            objectName: "playLabel"
                            anchors.centerIn: parent
                            text: gm.isPlaying ? root.tr("Ⅱ 暂停", "Ⅱ Pause") : root.tr("▶  播放", "▶  Play")
                            font.family: root.uiFont
                            font.pixelSize: 13
                            font.bold: true
                            color: root.playText
                        }
                        MouseArea { id: playMa; objectName: "playButton"; anchors.fill: parent; hoverEnabled: true; enabled: gm.hasScore; cursorShape: Qt.PointingHandCursor; onClicked: gm.triggerPlayToggle() }
                        QQC.ToolTip.visible: playMa.containsMouse; QQC.ToolTip.delay: 300
                        QQC.ToolTip.text: root.tr("播放 / 暂停试听 (Space)", "Play / Pause (Space)")
                    }

                    Rectangle {
                        visible: root.width >= (root.cjk ? 1260 : 1380)
                        width: 1; height: 18; color: root.divCol
                    }

                    Rectangle {
                        visible: root.width >= (root.cjk ? 1260 : 1380)
                        implicitWidth: palTxt.implicitWidth + 16; height: root.isMac ? 24 : 28; radius: root.isMac ? 12 : 14
                        color: palMa.containsMouse ? root.btnHover : root.btnBg
                        border.width: 1; border.color: root.btnBorder
                        scale: palMa.pressed ? 0.96 : 1.0
                        Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }
                        Behavior on color { ColorAnimation { duration: 130; easing.type: Easing.OutCubic } }
                        Text { id: palTxt; anchors.centerIn: parent; text: root.tr("♪ 符号面板", "♪ Palettes"); font.family: root.uiFont; font.pixelSize: 12; font.weight: Font.Medium; color: root.textMain }
                        MouseArea { id: palMa; objectName: "qaPalettes"; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: gm.triggerPalettes() }
                    }

                    Rectangle {
                        visible: root.width >= (root.cjk ? 1260 : 1380)
                        implicitWidth: prtTxt.implicitWidth + 16; height: root.isMac ? 24 : 28; radius: root.isMac ? 12 : 14
                        opacity: gm.hasScore ? 1.0 : 0.42
                        color: prtMa.containsMouse && gm.hasScore ? root.btnHover : root.btnBg
                        border.width: 1; border.color: root.btnBorder
                        scale: prtMa.pressed && gm.hasScore ? 0.96 : 1.0
                        Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }
                        Behavior on color { ColorAnimation { duration: 130; easing.type: Easing.OutCubic } }
                        Text { id: prtTxt; anchors.centerIn: parent; text: root.tr("分谱", "Parts"); font.family: root.uiFont; font.pixelSize: 12; font.weight: Font.Medium; color: root.textMain }
                        MouseArea { id: prtMa; objectName: "nativeParts"; anchors.fill: parent; hoverEnabled: true; enabled: gm.hasScore; cursorShape: Qt.PointingHandCursor; onClicked: gm.triggerPartsDialog() }
                    }

                    Rectangle {
                        visible: root.width >= (root.cjk ? 1260 : 1380)
                        implicitWidth: mixTxt.implicitWidth + 16; height: root.isMac ? 24 : 28; radius: root.isMac ? 12 : 14
                        color: mixMa.containsMouse ? root.btnHover : root.btnBg
                        border.width: 1; border.color: root.btnBorder
                        scale: mixMa.pressed ? 0.96 : 1.0
                        Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }
                        Behavior on color { ColorAnimation { duration: 130; easing.type: Easing.OutCubic } }
                        Text { id: mixTxt; anchors.centerIn: parent; text: root.tr("混音", "Mixer"); font.family: root.uiFont; font.pixelSize: 12; font.weight: Font.Medium; color: root.textMain }
                        MouseArea { id: mixMa; objectName: "qaMixer"; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: gm.triggerMixer() }
                    }

                    Rectangle {
                        visible: gm.omrComparePages.length > 0 && root.width >= (root.cjk ? 1200 : 1260)
                        implicitWidth: cmpTxt.implicitWidth + 16; height: root.isMac ? 24 : 28; radius: root.isMac ? 12 : 14
                        color: gm.showOmrCompare ? "#1D7A4F" : (cmpMa.containsMouse ? root.btnHover : root.btnBg)
                        border.width: 1; border.color: gm.showOmrCompare ? "#16623E" : root.btnBorder
                        Text { id: cmpTxt; anchors.centerIn: parent; text: root.tr("原稿对照", "Scan"); font.family: root.uiFont; font.pixelSize: 12; font.bold: gm.showOmrCompare; color: gm.showOmrCompare ? "#FFFFFF" : root.textMain }
                        MouseArea { id: cmpMa; objectName: "toggleComparison"; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: gm.showOmrCompare = !gm.showOmrCompare }
                    }
                }
            }

            // 7. Right Flexible Spacer (keeps Transport Dock centered)
            Item {
                id: rightSpacer
                Layout.fillWidth: true
                Layout.minimumWidth: 10
                Layout.fillHeight: true
            }

            // 8. Subtle Document Context Pill
            Rectangle {
                visible: gm.hasScore && !root.compactBrand
                implicitWidth: Math.min(156, scoreLbl.implicitWidth + 20)
                height: 28; radius: 14
                color: root.pillBg
                border.width: 1; border.color: root.btnBorder

                RowLayout {
                    anchors.fill: parent; anchors.leftMargin: 9; anchors.rightMargin: 9; spacing: 5
                    Rectangle {
                        visible: gm.scoreModified
                        width: 6; height: 6; radius: 3
                        color: root.accentBg
                    }
                    Text {
                        id: scoreLbl
                        Layout.fillWidth: true
                        text: gm.scoreTitle + " · " + root.trFmt("%1 小节", "%1 bars", [gm.measureCount])
                        font.family: root.uiFont; font.pixelSize: 12
                        color: root.textMuted
                        elide: Text.ElideRight
                    }
                }
            }

            // 9. Right Export CTA & More Export Formats
            RowLayout {
                id: exportRow
                spacing: 4
                Layout.alignment: Qt.AlignVCenter

                Rectangle {
                    implicitWidth: pdfTxt.implicitWidth + 20; height: 31; radius: 7
                    opacity: gm.hasScore ? 1.0 : 0.42
                    color: pdfMa.containsMouse && gm.hasScore ? root.accentHover : root.accentBg
                    scale: pdfMa.pressed && gm.hasScore ? 0.96 : 1.0
                    Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }
                    Behavior on color { ColorAnimation { duration: 130; easing.type: Easing.OutCubic } }
                    Text { id: pdfTxt; anchors.centerIn: parent; text: root.tr("导出 PDF", "Export PDF"); font.family: root.uiFont; font.pixelSize: 12; font.bold: true; color: "#FFFFFF" }
                    MouseArea { id: pdfMa; objectName: "quickPdf"; anchors.fill: parent; hoverEnabled: true; enabled: gm.hasScore; cursorShape: Qt.PointingHandCursor; onClicked: gm.exportCurrentScorePdfQuick() }
                    QQC.ToolTip.visible: pdfMa.containsMouse; QQC.ToolTip.delay: 450
                    QQC.ToolTip.text: root.tr("按乐谱页面设置一键导出 PDF", "Export PDF with score page settings")
                }

                Rectangle {
                    visible: root.width >= (root.cjk ? 1260 : 1440)
                    implicitWidth: expTxt.implicitWidth + 14; height: 30; radius: 7
                    opacity: gm.hasScore ? 1.0 : 0.42
                    color: expMa.containsMouse && gm.hasScore ? root.btnHover : root.btnBg
                    border.width: 1; border.color: root.btnBorder
                    scale: expMa.pressed && gm.hasScore ? 0.96 : 1.0
                    Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }
                    Text { id: expTxt; anchors.centerIn: parent; text: root.tr("更多", "Export…"); font.family: root.uiFont; font.pixelSize: 12; font.weight: Font.Medium; color: root.textMain }
                    MouseArea { id: expMa; objectName: "exportScore"; anchors.fill: parent; hoverEnabled: true; enabled: gm.hasScore; cursorShape: Qt.PointingHandCursor; onClicked: gm.triggerExportScore() }
                }
            }

            Rectangle { width: 1; height: 18; color: root.divCol }

            // 10. Theme & 10-Language Conservatory Selector Pill
            RowLayout {
                id: optionsRow
                spacing: 4
                Layout.alignment: Qt.AlignVCenter
                Layout.rightMargin: 2

                Rectangle {
                    implicitWidth: thTxt.implicitWidth + 14; height: 29; radius: 7
                    color: thMa.containsMouse ? root.btnHover : root.btnBg
                    border.width: 1; border.color: root.btnBorder
                    scale: thMa.pressed ? 0.96 : 1.0
                    Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }
                    Text {
                        id: thTxt; anchors.centerIn: parent
                        text: gm.isDarkMode ? root.tr("暗夜", "Dark") : root.tr("浅色", "Light")
                        font.family: root.uiFont; font.pixelSize: 12; font.weight: Font.Medium; color: root.textMain
                    }
                    MouseArea { id: thMa; objectName: "theme"; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: gm.toggleTheme() }
                }

                Rectangle {
                    id: langPill
                    implicitWidth: lnTxt.implicitWidth + 16; height: 29; radius: 7
                    color: lnMa.containsMouse ? root.btnHover : root.btnBg
                    border.width: 1; border.color: root.btnBorder
                    scale: lnMa.pressed ? 0.96 : 1.0
                    Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }
                    Text {
                        id: lnTxt; anchors.centerIn: parent
                        text: gm.langShortLabel + " ▾"
                        font.family: root.uiFont; font.pixelSize: 12; font.weight: Font.Medium; color: root.textMain
                    }
                    MouseArea {
                        id: lnMa
                        objectName: "languagePicker"
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: langMenu.open()
                    }
                    QQC.ToolTip.visible: lnMa.containsMouse; QQC.ToolTip.delay: 450
                    QQC.ToolTip.text: root.tr("选择界面语言", "Select Interface Language")

                    QQC.Menu {
                        id: langMenu
                        y: langPill.height + 3
                        width: 190

                        Repeater {
                            model: gm.availableLanguages
                            delegate: QQC.MenuItem {
                                id: lmi
                                required property var modelData
                                objectName: "langOption_" + lmi.modelData.code
                                text: (gm.langCode === lmi.modelData.code ? "✓  " : "    ") + lmi.modelData.nativeName
                                font.family: root.uiFont
                                font.pixelSize: 13
                                font.bold: gm.langCode === lmi.modelData.code
                                onTriggered: gm.setLanguage(lmi.modelData.code)
                            }
                        }
                    }
                }
            }

            // 11. Inline Native Windows Min / Max / Close Controls (hidden on macOS where OS provides traffic lights)
            RowLayout {
                id: windowButtons
                visible: !root.isMac && root.windowVisibility !== Window.FullScreen
                spacing: 0
                Layout.fillHeight: true

                Rectangle {
                    width: 42; Layout.fillHeight: true
                    color: minMa.containsMouse ? root.btnHover : "transparent"
                    Behavior on color { ColorAnimation { duration: 110 } }
                    Text { anchors.centerIn: parent; text: "─"; font.pixelSize: 11; color: root.textMuted }
                    MouseArea { id: minMa; objectName: "minimizeWindowButton"; anchors.fill: parent; hoverEnabled: true; onClicked: root.showWindowMinimizedRequested() }
                }

                Rectangle {
                    width: 42; Layout.fillHeight: true
                    color: maxMa.containsMouse ? root.btnHover : "transparent"
                    Behavior on color { ColorAnimation { duration: 110 } }
                    Text { anchors.centerIn: parent; text: root.windowVisibility === Window.Maximized ? "❐" : "□"; font.pixelSize: 12; color: root.textMuted }
                    MouseArea { id: maxMa; objectName: "maximizeWindowButton"; anchors.fill: parent; hoverEnabled: true; onClicked: root.toggleWindowMaximizedRequested() }
                }

                Rectangle {
                    width: 44; Layout.fillHeight: true
                    color: clsMa.containsMouse ? "#C42B1C" : "transparent"
                    Behavior on color { ColorAnimation { duration: 110 } }
                    Text { anchors.centerIn: parent; text: "✕"; font.pixelSize: 12; color: clsMa.containsMouse ? "#FFFFFF" : root.textMuted }
                    MouseArea { id: clsMa; objectName: "closeWindowButton"; anchors.fill: parent; hoverEnabled: true; onClicked: root.closeWindowRequested() }
                }
            }
        }
    }
}
