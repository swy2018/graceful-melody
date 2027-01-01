/*
 * SPDX-License-Identifier: GPL-3.0-only
 * 丝竹雅韵 (Graceful Melody) v0.5.0 — Unified Single-Process Central Workspace
 * Houses:
 *   - Drag-and-Drop File Router (.pdf/.png/.jpg -> OMR Mode 1, .mscz/.musicxml -> Live Canvas)
 *   - Center SplitView: Optional OMR Original Scan Viewer (Multi-page + Zoom 100% + Rotate 90°)
 *                       | Permanent 60fps C++ NotationView Canvas
 *   - Right Contextual Studio Panel (Responsive 348–388px, crisp Microsoft YaHei UI, Warm Ivory cards)
 *   - Enlarged Jianpu Lightbox Overlay
 */

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls as QQC
import QtQuick.Layouts

import Muse.Ui
import Muse.UiComponents
import MuseScore.AppShell
import MuseScore.NotationScene

FocusScope {
    id: root
    objectName: "qaStudioRoot"

    property bool isNavigatorVisible: false
    property bool isBraillePanelVisible: false
    property alias paintView: notationView.paintView
    property alias defaultNavigationControl: notationView.defaultNavigationControl
    property alias controller: gm
    property alias scopeRangeInput: mode0Panel.scopeRangeInput
    property alias bowingRangeInput: mode2Panel.bowingRangeInput
    property alias videRangeInput: mode2Panel.videRangeInput
    property alias jpEdit: mode3Panel.jpEdit
    property alias commandPaletteOverlay: overlaysLayer.commandPaletteOverlay
    property alias cmdSearchInput: overlaysLayer.cmdSearchInput
    property alias cmdListView: overlaysLayer.cmdListView
    property var partbookFiles: []
    property bool partbookCueNotes: false
    property bool partbookDuplexBooklets: true
    property bool partbookEngravePdf: true
    property bool partbookContinuousRehearsals: false
    property var partbookSelectedSeats: []
    property string batchReferencePath: ""

    // Local UI state for studio controls
    property string selectedClef: "treble"
    property int selectedOctave: 0
    property int selectedStaffIndex: -1
    property int selectedJianpuPartIndex: 0
    property bool transposeKeysChecked: true
    property string omrEngine: "external_provider"
    property bool showEndpointConfig: false
    property var mergeFiles: []
    property string dictFilter: ""
    property real scanZoom: 1.0
    property int scanRotation: 0
    property bool showJianpuLightbox: false
    property real jianpuLightboxZoom: 1.0
    property int generatedJianpuPart: -1
    property bool showLibrarianTab: false
    property string errataPartPath: ""
    property string errataPartId: ""
    property int bowingSourceIndex: 0
    property var bowingTargetIndices: []
    property string videMode: "mark"
    property int condenseIdx1: 0
    property int condenseIdx2: 1
    property int subPartIndex: 0
    property string subTargetInst: "clarinet_a"
    property bool showHistoricalCrooks: false
    property bool subPreserveKeylessBrass: false
    property bool pitchModeKeylessBrass: false
    property string layoutPreset: "b4"
    property bool pageTurnStartOnVerso: false
    property var batchFiles: []
    property string batchTask: "concert_layout"
    property string batchPartId: ""
    property bool batchPartIdFromChip: false
    property bool showPublishingTools: false
    property string publishingCategory: "all"
    property string rehearsalStyle: "letters_skip_i"
    property int divisiPartIndex: 0
    property string clefTarget: "auto_ledger"
    property string deskRosterPreset: "classical_12_10_8_8_6"
    property string scoreOrderPreset: "philharmonic_full"
    property string hygieneStyle: "parentheses"
    property bool showCommandPalette: false
    property string cmdPaletteQuery: ""
    property int cmdPaletteIndex: 0
    readonly property string sampleJianpu: "1=D 4/4\n| 3 2 1 7, | 6, 5, 6, 7, |"
    property string lastGeneratedDraft: sampleJianpu
    readonly property bool generatedText: generatedJianpuPart >= 0 && jpEdit !== null && jpEdit.text.trim() === gm.jianpuText.trim()
    readonly property bool matchingJianpu: generatedText && generatedJianpuPart === selectedJianpuPartIndex
    readonly property bool canLoadJianpu: !gm.sidecarBusy && jpEdit !== null && jpEdit.text.trim().length > 0
        && (!generatedText || matchingJianpu)
    onMatchingJianpuChanged: if (!matchingJianpu) showJianpuLightbox = false
    property bool dragHovering: false

    GracefulMelodyController {
        id: gm
        Component.onCompleted: gm.init()
    }

    readonly property bool textInputFocused: {
        var f = Window.window ? Window.window.activeFocusItem : null
        return f !== null && (f instanceof TextInput || f instanceof TextEdit)
    }

    // B12-R4-01: Global Ctrl+Z / Ctrl+Y dispatch is unified in ApplicationActionController::doGlobalUndo/doGlobalRedo
    // (no competing QML Undo/Redo Shortcut that would cause Qt shortcut ambiguity).

    Shortcut {
        sequence: "Ctrl+K"
        enabled: !gm.isNoteInput && !gm.showAboutModal && !gm.showExtensionsModal && !gm.showOnboardingModal
                 && !root.showJianpuLightbox && !replaceDraft.visible
                 && (!root.textInputFocused || root.showCommandPalette)
        onActivated: {
            if (root.showCommandPalette) root.closeCommandPalette()
            else root.openCommandPalette()
        }
    }

    Shortcut {
        sequence: "Ctrl+\\"
        enabled: !gm.isNoteInput && !gm.showAboutModal && !gm.showExtensionsModal && !gm.showOnboardingModal
                 && !root.showJianpuLightbox && !replaceDraft.visible && !root.showCommandPalette
                 && !root.textInputFocused
        onActivated: gm.toggleStudioPanel()
    }

    function openCommandPalette() {
        root.cmdPaletteQuery = ""
        root.showCommandPalette = true
        cmdSearchInput.text = ""
        root.cmdPaletteIndex = commandPaletteOverlay.firstEnabledIndex(commandPaletteOverlay.filteredCommands)
        cmdListView.positionViewAtIndex(root.cmdPaletteIndex, ListView.Contain)
        cmdSearchInput.forceActiveFocus()
    }

    function closeCommandPalette() {
        root.showCommandPalette = false
        root.releaseEditorFocus()
    }

    Connections {
        target: gm
        function onShellStateChanged() {
            if (root.showCommandPalette && (gm.showAboutModal || gm.showExtensionsModal || gm.showOnboardingModal)) {
                root.showCommandPalette = false
            }
        }
        function onJianpuGenerated(txt) {
            root.lastGeneratedDraft = txt
            root.generatedJianpuPart = root.selectedJianpuPartIndex
            root.showJianpuLightbox = false
            jpEdit.text = txt
        }
        function onScoreReplaced() {
            if (replaceDraft.visible) replaceDraft.reject()
            if (root.generatedText) jpEdit.clear()
            root.lastGeneratedDraft = jpEdit.text === root.sampleJianpu ? root.sampleJianpu : ""
            root.generatedJianpuPart = -1
            root.selectedStaffIndex = -1
            root.selectedJianpuPartIndex = 0
            root.selectedOctave = 0
            root.errataPartId = ""
            if (root.batchPartIdFromChip) {
                root.batchPartId = ""
                root.batchPartIdFromChip = false
            }
            root.bowingSourceIndex = 0
            root.bowingTargetIndices = []
            root.divisiPartIndex = 0
            scopeRangeInput.text = ""
            bowingRangeInput.text = ""
            videRangeInput.text = ""
        }
        function onScoreStateChanged() {
            if (root.selectedStaffIndex >= gm.partsList.length) {
                root.selectedStaffIndex = -1
            }
            if (root.selectedJianpuPartIndex >= gm.partsList.length) {
                root.selectedJianpuPartIndex = 0
            }
            if (root.errataPartId.length > 0) {
                const exists = gm.partsList.some(function(p, idx) {
                    const pid = p && p.partId ? String(p.partId) : ("P" + (idx + 1))
                    return pid === root.errataPartId
                })
                if (!exists) root.errataPartId = ""
            }
            if (root.bowingSourceIndex >= gm.partsList.length) {
                root.bowingSourceIndex = 0
            }
            if (root.divisiPartIndex >= gm.partsList.length) {
                root.divisiPartIndex = 0
            }
            if (root.condenseIdx1 >= gm.partsList.length) root.condenseIdx1 = 0
            if (root.condenseIdx2 >= gm.partsList.length || root.condenseIdx2 === root.condenseIdx1) {
                root.condenseIdx2 = gm.partsList.length > 1 ? (root.condenseIdx1 === 0 ? 1 : 0) : 0
            }
            if (root.subPartIndex >= gm.partsList.length) root.subPartIndex = 0
            if (root.bowingTargetIndices.length > 0) {
                const kept = root.bowingTargetIndices.filter(function(idx) {
                    return idx >= 0 && idx < gm.partsList.length && idx !== root.bowingSourceIndex
                })
                if (kept.length !== root.bowingTargetIndices.length) {
                    root.bowingTargetIndices = kept
                }
            }
        }
    }

    readonly property bool isMac: Qt.platform.os === "osx"
    readonly property string lang: gm.langCode || (gm.isZhLang ? "zh_CN" : "en")
    readonly property bool zh: gm.isZhLang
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
    // The notation dock may keep its old width during a language or DPI change.
    readonly property real viewportWidth: Math.min(width, Window.window
        ? Math.max(0, Window.window.width - mapToItem(null, 0, 0).x) : width)
    readonly property bool compactWorkspace: viewportWidth > 0 && viewportWidth < 1320
    readonly property real defaultStudioPanelWidth: root.isMac
        ? (root.viewportWidth >= 1880 ? 356 : (root.viewportWidth >= 1360 ? 320 : 304))
        : (root.compactWorkspace ? 348 : 388)
    readonly property real minStudioPanelWidth: root.isMac ? 296 : (root.compactWorkspace ? 304 : 320)
    readonly property real maxStudioPanelWidth: {
        var compareReserve = omrComparePane.visible ? (Math.max(260, omrComparePane.width || 340) + 120) : 0
        var budget = Math.floor(root.viewportWidth - compareReserve - 120)
        var pctCap = Math.floor(root.viewportWidth * (omrComparePane.visible ? 0.36 : 0.42))
        return Math.min(460, Math.max(root.minStudioPanelWidth, Math.min(budget, pctCap)))
    }

    // Option A: Vienna Urtext Editorial Light (default) + Obsidian Dark
    readonly property color panelBg: dark ? "#252930" : "#FAF8F3"
    readonly property color cardBg: dark ? "#2E333C" : "#FFFFFF"
    readonly property color fieldBg: dark ? "#1F2229" : "#F7F4EE"
    readonly property color chipBg: dark ? "#383E49" : "#F3F0E8"
    readonly property color chipHover: dark ? "#444B58" : "#EAE4D8"
    readonly property color chipActiveBg: dark ? "#4A2630" : "#F7E9EB"
    readonly property color chipActiveBorder: dark ? "#D95B6D" : "#9E2A3B"
    readonly property color chipActiveText: dark ? "#FFD6DC" : "#8E2233"
    readonly property color lineCol: dark ? "#3E4552" : "#E6E0D5"
    readonly property color accentCol: dark ? "#C84B5D" : "#9E2A3B"
    readonly property color accentHover: dark ? "#B53B4C" : "#872231"
    readonly property color textPrimary: dark ? "#F5F6F8" : "#1C1917"
    readonly property color textSecondary: dark ? "#BAC2CF" : "#6B655D"
    readonly property color warnBg: dark ? "#45371E" : "#FDF5E6"
    readonly property color warnBorder: dark ? "#8F6E2E" : "#E5C98E"
    readonly property color warnText: dark ? "#FFD98E" : "#7B500A"
    readonly property color okBg: dark ? "#1E4532" : "#E6F3EC"
    readonly property color okBorder: dark ? "#34845C" : "#B4DEC6"
    readonly property color okText: dark ? "#7CE6B2" : "#1B5E3F"
    readonly property color errBg: dark ? "#4A2229" : "#FCECEE"
    readonly property color errBorder: dark ? "#9E3B49" : "#E6B4BC"
    readonly property color errText: dark ? "#FF9AA8" : "#8E1F2E"


    function generateJianpu(mode) {
        if (gm.sidecarBusy || !gm.hasScore) return
        if (jpEdit.text.trim().length && jpEdit.text !== root.lastGeneratedDraft) {
            replaceDraft.mode = mode
            replaceDraft.part = root.selectedJianpuPartIndex
            replaceDraft.open()
            return
        }
        gm.runJianpuFromCurrent(mode, root.selectedJianpuPartIndex)
    }

    QQC.Dialog {
        id: replaceDraft
        anchors.centerIn: parent
        width: Math.min(root.width - 32, 450)
        modal: true
        focus: true
        property string mode
        property int part
        title: root.tr("替换手动编辑的简谱？", "Replace your edited Jianpu?")
        contentItem: ColumnLayout {
            spacing: 16
            QQC.Label {
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                text: root.tr("重新生成会覆盖当前简谱草稿。保留草稿可继续编辑。", "Generating a new draft will replace your edits. Keep the draft to continue editing.")
            }
            RowLayout {
                Layout.alignment: Qt.AlignRight
                QQC.Button {
                    id: keepDraft
                    objectName: "keepJianpu"
                    text: root.tr("保留草稿", "Keep draft")
                    onClicked: replaceDraft.reject()
                }
                QQC.Button {
                    objectName: "replaceJianpu"
                    enabled: gm.hasScore && !gm.sidecarBusy && replaceDraft.part === root.selectedJianpuPartIndex
                    text: root.tr("重新生成", "Generate again")
                    onClicked: replaceDraft.accept()
                }
            }
        }
        onOpened: keepDraft.forceActiveFocus()
        onAccepted: gm.runJianpuFromCurrent(mode, part)
    }

    function partDisplayLabel(p, idx) {
        const pid = (p && p.partId) ? String(p.partId) : ("P" + (idx + 1))
        const nm = (p && p.name) ? String(p.name) : ((root.tr("声部 ", "Part ")) + (idx + 1))
        return pid + " · " + nm
    }

    function allPartComboLabels(firstLabel) {
        var out = []
        if (firstLabel && firstLabel.length > 0) out.push(firstLabel)
        for (var i = 0; i < gm.partsList.length; ++i) {
            out.push(root.partDisplayLabel(gm.partsList[i], i))
        }
        return out
    }

    function isStringPartName(name) {
        const low = String(name || "").toLowerCase()
        // B9/GM08/GM2_09/GM3_06/GM9_13: Exclude wind/brass/percussion/steel-pan/plucked/keyboard compounds & MuseScore abbreviations
        // (e.g. Triple/Four Cello Steel Pans, Cb. Bu., Reed Contrabass, Contrabassoon, Contrabass Recorder, Cb. Cl./Bsn./Tbn./Tb./Sar./Mrm./Oph./Rec.)
        if (/(?:\breed\b|steel\s*pans?|steel\s*drums?|recorder|blockfl[öo]te|bassoon|basson|fagott?|sarrusophone|clarinet|klarinett|clarinette|basset|trombone|posaune|tuba|sax|fl[uûoö]te|flaut[oi]|travers[oi]|horn|cor(?:\s|$)|corno|trumpet|trompet|tromba|cornet|flugelhorn|euphonium|baritone|bugle|ophicleide|serpent|cimbasso|oboe|hautbois|shawm|heckelphone|bagpipe|timpani|pauken|timbales|schlagzeug|drum|cymbal|marimba|xylophone|vibraphone|glockenspiel|chime|bell|gong|tam-tam|triangle|tambourine|castanet|harp|harfe|harpe|guitar|gitarre|lute|mandolin|banjo|ukulele|zither|balalaika|piano|klavier|organ|orgel|orgue|harpsichord|cembalo|clavecin|celesta|accordion|钢鼓|竖笛|木笛|长笛|双簧管|单簧管|低音管|大管|萨克斯|长号|大号|圆号|小号|定音鼓|鼓|镲|竖琴|吉他|钢琴|管风琴)/.test(low)) {
            return false
        }
        if (/(?:^|[^a-z])(?:fls?|obs?|cls?|bsns?|bns?|cbn|cfg|fg|sar|sax|hns?|hrns?|tpts?|trps?|tbns?|trbs?|tba|tb|oph|bgl|bu|timp|perc|mrm|hp|hpd|cel|pno|pf|org|rec|gtr|bal)\.?(?:[^a-z]|$)/.test(low)) {
            return false
        }
        // Aligned with backend orchestra_v093.py strings family (incl. Geige, String Bass, Violone, Contrabbasso, Vlns., Vlas., Vcs., Cbs., Dbs., Vcl., Vlc., Vln.Picc., Vc.Picc.)
        if (/(?:violins?|violino|\bviolon\b|geigen?|violas?|bratschen?|violoncell[oi]s?|\bcellos?\b|contrabass(?:es)?|kontrabass|contrebasse|contrabbass[oi]|double\s*bass(?:es)?|string\s*bass(?:es)?|\bviolone\b|提琴|低音提琴|倍大提琴)/.test(low)) {
            return true
        }
        return /(?:^|[^a-z])(?:vlns?|vlas?|vcs?|vcls?|vlcs?|cbs?|dbs?|d\.b)\.?(?:[^a-z]|$)/.test(low)
    }

    function selectStringBowingTargets() {
        var next = []
        for (var i = 0; i < gm.partsList.length; ++i) {
            if (i === root.bowingSourceIndex) continue
            const p = gm.partsList[i]
            if (p && root.isStringPartName(p.name)) next.push(i)
        }
        root.bowingTargetIndices = next
    }


    function releaseEditorFocus() {
        notationView.forceActiveFocus()
    }

    function currentTargetPartLabel() {
        if (root.selectedStaffIndex < 0 || root.selectedStaffIndex >= gm.partsList.length) {
            if (gm.selectionRangeLabel.length && !scopeRangeInput.text.trim().length)
                return root.tr("所选谱表", "Selected staves")
            return root.tr("全部声部", "All Parts")
        }
        var p = gm.partsList[root.selectedStaffIndex]
        return p && p.name ? String(p.name) : ((root.tr("声部 ", "Part ")) + (root.selectedStaffIndex + 1))
    }

    function currentScopeSummary() {
        var partTxt = root.currentTargetPartLabel()
        var manual = scopeRangeInput.text.trim()
        var rangeTxt = ""
        if (manual.length > 0) {
            rangeTxt = root.trFmt("区间 %1", "Range %1", [manual])
        } else if (gm.selectionRangeLabel.length > 0) {
            rangeTxt = gm.selectionRangeLabel
        } else {
            rangeTxt = root.tr("全曲", "Entire Score")
        }
        return partTxt + " · " + rangeTxt
    }

    // =========================================================================
    // Unified Horizontal SplitView:
    //   Optional OMR Scan Compare | 60fps C++ NotationView | Resizable & Collapsible Studio Panel
    // =========================================================================
    QQC.SplitView {
        id: workspaceSplit
        width: root.viewportWidth
        height: root.height
        orientation: Qt.Horizontal

        handle: Rectangle {
            id: splitHandle
            implicitWidth: 5
            implicitHeight: 5
            color: "transparent"
            Rectangle {
                anchors.horizontalCenter: parent.horizontalCenter
                anchors.top: parent.top
                anchors.bottom: parent.bottom
                width: splitHandle.QQC.SplitHandle.hovered || splitHandle.QQC.SplitHandle.pressed ? 2 : 1
                color: splitHandle.QQC.SplitHandle.hovered || splitHandle.QQC.SplitHandle.pressed ? root.accentCol : root.lineCol
                Behavior on color { ColorAnimation { duration: 120 } }
            }
        }

        // Optional Original Scan Comparison Pane (Extracted to GracefulMelodyOmrComparePane.qml)
        GracefulMelodyOmrComparePane {
            id: omrComparePane
            studio: root
            QQC.SplitView.preferredWidth: visible ? (root.compactWorkspace ? 320 : 440) : 0
            QQC.SplitView.minimumWidth: visible ? 260 : 0
            QQC.SplitView.maximumWidth: visible ? Math.min(540, Math.max(260, Math.floor(root.viewportWidth - (gm.studioPanelVisible ? root.minStudioPanelWidth : 0) - 220))) : 0
        }

        // PERMANENT 60-120fps C++ GPU Engraving Canvas (MuseScore 4.7.8 Core!)
        NotationView {
            id: notationView
            name: "MainNotationView"
            QQC.SplitView.fillWidth: true
            QQC.SplitView.fillHeight: true
            QQC.SplitView.minimumWidth: {
                var sideBudget = (omrComparePane.visible ? 340 : 0) + (gm.studioPanelVisible ? root.defaultStudioPanelWidth : 0) + 16
                return Math.min(360, Math.max(100, root.viewportWidth - sideBudget))
            }
            isNavigatorVisible: root.isNavigatorVisible
            isBraillePanelVisible: root.isBraillePanelVisible
            isMainView: true

            Rectangle {
                id: focusFrame
                objectName: "scanFocus"
                parent: notationView.paintView
                z: 20
                enabled: false
                visible: gm.showOmrCompare && opacity > 0
                color: "#16DF8D00"
                border.width: 2
                border.color: root.dark ? "#FFD57A" : "#A96304"
                radius: 4
                opacity: 0
                Connections {
                    target: gm
                    function onScanCheckLocated(x, y, width, height) {
                        fadeCheck.stop()
                        focusFrame.x = Math.max(0, x)
                        focusFrame.y = Math.max(0, y)
                        focusFrame.width = Math.min(width, focusFrame.parent.width - focusFrame.x)
                        focusFrame.height = Math.min(height, focusFrame.parent.height - focusFrame.y)
                        focusFrame.opacity = 1
                        fadeCheck.restart()
                    }
                    function onScoreReplaced() { focusFrame.opacity = 0 }
                }
                Connections {
                    target: notationView.paintView
                    function onViewportChanged() {
                        fadeCheck.stop()
                        focusFrame.opacity = 0
                    }
                }
                SequentialAnimation {
                    id: fadeCheck
                    PauseAnimation { duration: 1150 }
                    NumberAnimation { target: focusFrame; property: "opacity"; to: 0; duration: 420 }
                }
            }
        }

        // =====================================================================
        // Right Contextual Studio Panel (Drag-resizable + 1-click collapsible!)
        // =====================================================================
        Rectangle {
            id: studioPanel
            objectName: "studioPanel"
            visible: gm.studioPanelVisible
            QQC.SplitView.preferredWidth: visible ? root.defaultStudioPanelWidth : 0
            QQC.SplitView.minimumWidth: visible ? root.minStudioPanelWidth : 0
            QQC.SplitView.maximumWidth: visible ? root.maxStudioPanelWidth : 0
            QQC.SplitView.fillHeight: true
            clip: true
            color: root.panelBg

            ColumnLayout {
                anchors.fill: parent
                spacing: 0

                // Top Mode Banner + Live Latency & Status Strip
                Rectangle {
                    Layout.fillWidth: true
                    implicitHeight: topStripCol.implicitHeight + 16
                    color: root.cardBg

                    Rectangle { anchors.bottom: parent.bottom; anchors.left: parent.left; anchors.right: parent.right; height: 1; color: root.lineCol }

                    ColumnLayout {
                        id: topStripCol
                        anchors.fill: parent
                        anchors.margins: root.isMac ? 8 : 10
                        spacing: 6

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 6

                            Text {
                                Layout.fillWidth: true
                                text: {
                                    if (gm.activeMode === 0) return root.tr("电子谱精修", "Electronic Score Edit")
                                    if (gm.activeMode === 1) return root.tr("进谱与 AI 识谱", "Score Intake & OMR")
                                    if (gm.activeMode === 2) return root.tr("交响分谱拆合", "Parts, Merge & Cues")
                                    if (gm.activeMode === 3) return root.tr("五线谱与简谱", "Staff & Jianpu")
                                    return root.tr("交响乐理符号库", "Orchestral Markings")
                                }
                                font.family: root.uiFont
                                font.pixelSize: root.isMac ? 14 : 15
                                font.bold: true
                                color: root.textPrimary
                                elide: Text.ElideRight
                            }

                            Rectangle {
                                implicitWidth: cmdPillTxt.implicitWidth + (root.isMac ? 10 : 14)
                                height: 22; radius: 6
                                color: cmdPillMa.containsMouse ? root.chipActiveBg : root.chipBg
                                border.width: 1; border.color: cmdPillMa.containsMouse ? root.chipActiveBorder : root.lineCol
                                Text {
                                    id: cmdPillTxt; anchors.centerIn: parent
                                    text: root.isMac ? "⌘K" : root.tr("⌘ 快捷指令 Ctrl+K", "⌘ Ctrl+K")
                                    font.family: root.uiFont; font.pixelSize: 10; font.bold: true
                                    color: cmdPillMa.containsMouse ? root.chipActiveText : root.textPrimary
                                }
                                MouseArea {
                                    id: cmdPillMa; objectName: "openCommandPaletteBtn"
                                    anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                    onClicked: root.openCommandPalette()
                                }
                            }

                            Rectangle {
                                visible: gm.lastEditLatencyMs <= 0
                                implicitWidth: stageTagTxt.implicitWidth + 10
                                height: 22; radius: 6
                                color: root.chipBg
                                Text {
                                    id: stageTagTxt; anchors.centerIn: parent
                                    text: gm.activeMode === 1 ? (root.tr("阶段 Ⅰ", "Stage I")) : (root.tr("阶段 Ⅱ", "Stage II"))
                                    font.family: root.uiFont; font.pixelSize: 11; font.bold: true
                                    color: root.textSecondary
                                }
                            }

                            Rectangle {
                                visible: gm.lastEditLatencyMs > 0
                                implicitWidth: latTxt.implicitWidth + 10
                                height: 22; radius: 11
                                color: root.okBg
                                border.width: 1; border.color: root.okBorder
                                Text {
                                    id: latTxt; anchors.centerIn: parent
                                    text: gm.lastEditLatencyMs.toFixed(1) + " ms"
                                    font.family: root.uiFont; font.pixelSize: 11; font.bold: true
                                    color: root.okText
                                }
                            }

                            Rectangle {
                                implicitWidth: 22; height: 22; radius: 6
                                color: collapseMa.containsMouse ? root.chipActiveBg : root.chipBg
                                border.width: 1; border.color: collapseMa.containsMouse ? root.chipActiveBorder : root.lineCol
                                Text {
                                    anchors.centerIn: parent
                                    text: "⟩"
                                    font.family: root.uiFont; font.pixelSize: 12; font.bold: true
                                    color: collapseMa.containsMouse ? root.chipActiveText : root.textPrimary
                                }
                                MouseArea {
                                    id: collapseMa; objectName: "collapseStudioPanelBtn"
                                    anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                    onClicked: gm.studioPanelVisible = false
                                }
                                QQC.ToolTip.visible: collapseMa.containsMouse
                                QQC.ToolTip.delay: 300
                                QQC.ToolTip.text: root.trFmt("收起右侧工具栏 (%1)", "Hide Studio Panel (%1)", [root.isMac ? "⌘\\" : "Ctrl+\\"])
                            }
                        }

                        // Apple-style Sliding-Thumb Segmented Control (精修工具 | 历史记录)
                        Rectangle {
                            id: segTrack
                            visible: gm.activeMode === 0
                            Layout.fillWidth: true
                            height: 34; radius: 8
                            color: root.dark ? "#1E2228" : "#ECE7DC"

                            Rectangle {
                                id: segThumb
                                y: 3
                                x: gm.showHistoryTab ? (segTrack.width / 2 + 1) : 3
                                width: Math.max(0, segTrack.width / 2 - 4)
                                height: segTrack.height - 6
                                radius: 6
                                color: root.cardBg
                                border.width: 1
                                border.color: root.lineCol
                                Behavior on x { NumberAnimation { duration: 190; easing.type: Easing.OutCubic } }
                            }

                            RowLayout {
                                anchors.fill: parent
                                spacing: 0

                                Item {
                                    Layout.fillWidth: true; Layout.fillHeight: true
                                    Text {
                                        anchors.centerIn: parent
                                        text: root.tr("精修工具", "Edit Tools")
                                        font.family: root.uiFont; font.pixelSize: 13; font.bold: !gm.showHistoryTab
                                        color: !gm.showHistoryTab ? root.textPrimary : root.textSecondary
                                    }
                                    MouseArea { objectName: "editToolsTab"; anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: gm.showHistoryTab = false }
                                }

                                Item {
                                    Layout.fillWidth: true; Layout.fillHeight: true
                                    Text {
                                        anchors.centerIn: parent
                                        text: root.tr("历史记录", "History")
                                        font.family: root.uiFont; font.pixelSize: 13; font.bold: gm.showHistoryTab
                                        color: gm.showHistoryTab ? root.textPrimary : root.textSecondary
                                    }
                                    MouseArea { objectName: "historyTab"; anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: gm.showHistoryTab = true }
                                }
                            }
                        }

                        // Apple-style Sliding-Thumb Segmented Control for Mode 2 (拆合与提示音 | 乐团谱务台)
                        Rectangle {
                            id: splitSegTrack
                            visible: gm.activeMode === 2
                            Layout.fillWidth: true
                            height: 34; radius: 8
                            color: root.dark ? "#1E2228" : "#ECE7DC"

                            Rectangle {
                                id: splitSegThumb
                                y: 3
                                x: root.showLibrarianTab ? (splitSegTrack.width / 2 + 1) : 3
                                width: Math.max(0, splitSegTrack.width / 2 - 4)
                                height: splitSegTrack.height - 6
                                radius: 6
                                color: root.cardBg
                                border.width: 1
                                border.color: root.lineCol
                                Behavior on x { NumberAnimation { duration: 190; easing.type: Easing.OutCubic } }
                            }

                            RowLayout {
                                anchors.fill: parent
                                spacing: 0

                                Item {
                                    Layout.fillWidth: true; Layout.fillHeight: true
                                    Text {
                                        anchors.centerIn: parent
                                        text: root.tr("拆合与提示音", "Split & Cues")
                                        font.family: root.uiFont; font.pixelSize: 13; font.bold: !root.showLibrarianTab
                                        color: !root.showLibrarianTab ? root.textPrimary : root.textSecondary
                                    }
                                    MouseArea { objectName: "splitToolsTab"; anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: root.showLibrarianTab = false }
                                }

                                Item {
                                    Layout.fillWidth: true; Layout.fillHeight: true
                                    Text {
                                        anchors.centerIn: parent
                                        text: root.tr("乐团谱务台", "Librarian Desk")
                                        font.family: root.uiFont; font.pixelSize: 13; font.bold: root.showLibrarianTab
                                        color: root.showLibrarianTab ? root.textPrimary : root.textSecondary
                                    }
                                    MouseArea { objectName: "librarianTab"; anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: root.showLibrarianTab = true }
                                }
                            }
                        }

                        // Status feedback line + live busy spinner for all sidecar operations
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 6
                            visible: gm.sidecarBusy || workspaceMsgText.text.length > 0

                            QQC.BusyIndicator {
                                objectName: "workspaceBusySpinner"
                                visible: gm.sidecarBusy
                                running: gm.sidecarBusy
                                Layout.preferredWidth: 16
                                Layout.preferredHeight: 16
                                Layout.alignment: Qt.AlignTop
                            }

                            Text {
                                id: workspaceMsgText
                                objectName: "workspaceMessage"
                                textFormat: Text.PlainText
                                Layout.minimumWidth: 0
                                Layout.fillWidth: true
                                text: gm.sidecarError.length > 0 ? gm.sidecarError : (gm.sidecarBusy ? gm.sidecarMessage : (gm.showOmrCompare && gm.lastOmrSummary.length > 0 ? gm.lastOmrSummary : (gm.statusBanner.length > 0 ? gm.statusBanner : gm.sidecarMessage)))
                                font.family: root.uiFont
                                font.pixelSize: 12
                                color: gm.sidecarError.length > 0 ? (root.dark ? "#FF8A80" : "#C42B1C") : root.textSecondary
                                wrapMode: Text.Wrap
                            }
                        }
                    }
                }

                // =============================================================
                // Mode Content Stack (All 5 contextual tools beside live canvas)
                // =============================================================
                StackLayout {
                    id: modeStack
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    currentIndex: gm.activeMode

                    onCurrentIndexChanged: {
                        modeFadeAnim.restart()
                        if (gm.activeMode === 1 && !gm.sidecarBusy && gm.omrProviderStatus.mode === undefined) {
                            gm.refreshOmrProviderStatus()
                        }
                    }

                    ParallelAnimation {
                        id: modeFadeAnim
                        NumberAnimation { target: modeStack; property: "opacity"; from: 0.72; to: 1.0; duration: 155; easing.type: Easing.OutCubic }
                    }


                    GracefulMelodyMode0RefinePanel {
                        id: mode0Panel
                        studio: root
                    }

                    GracefulMelodyMode1ImportPanel {
                        id: mode1Panel
                        studio: root
                    }

                    GracefulMelodyMode2LibrarianPanel {
                        id: mode2Panel
                        studio: root
                    }

                    GracefulMelodyMode3JianpuPanel {
                        id: mode3Panel
                        studio: root
                    }

                    GracefulMelodyMode4SymbolPanel {
                        id: mode4Panel
                        studio: root
                    }

                }
            }
        }
    }


    // Floating slim right-edge reopen handle when Studio Panel is collapsed
    Rectangle {
        id: studioReopenTab
        visible: !gm.studioPanelVisible
        anchors.right: workspaceSplit.right
        anchors.rightMargin: -5
        anchors.verticalCenter: workspaceSplit.verticalCenter
        width: 24
        height: 60
        radius: 7
        z: 35
        color: reopenMa.containsMouse ? root.chipActiveBg : root.cardBg
        border.width: 1
        border.color: reopenMa.containsMouse ? root.chipActiveBorder : root.lineCol
        Text {
            anchors.centerIn: parent
            anchors.horizontalCenterOffset: -2
            text: "⟨"
            font.family: root.uiFont; font.pixelSize: 13; font.bold: true
            color: reopenMa.containsMouse ? root.chipActiveText : root.textPrimary
        }
        MouseArea {
            id: reopenMa
            objectName: "expandStudioPanelBtn"
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: gm.studioPanelVisible = true
        }
        QQC.ToolTip.visible: reopenMa.containsMouse
        QQC.ToolTip.delay: 300
        QQC.ToolTip.text: root.trFmt("展开右侧工具栏 (%1)", "Show Studio Panel (%1)", [root.isMac ? "⌘\\" : "Ctrl+\\"])
    }

    GracefulMelodyOverlays {
        id: overlaysLayer
        studio: root
    }
}
