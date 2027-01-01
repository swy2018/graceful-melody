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

Flickable {
    id: mode2Root
    required property var studio
    property alias bowingRangeInput: bowingRangeInput
    property alias videRangeInput: videRangeInput

    function isBrassCrook(k) {
        var s = String(k || "")
        return s.indexOf("horn_") === 0 || s.indexOf("trumpet_") === 0
    }
    function crookDisplayName(k) {
        var all = [
            { k: "clarinet_a", zh: "A调单簧管", en: "Cl. in A" },
            { k: "clarinet_bb", zh: "B♭单簧管", en: "Cl. in Bb" },
            { k: "clarinet_c", zh: "C调单簧管", en: "Cl. in C" },
            { k: "clarinet_eb", zh: "E♭小单簧管", en: "Cl. in Eb" },
            { k: "bass_clarinet_bb", zh: "B♭低音单簧管", en: "Bass Cl. Bb" },
            { k: "horn_f", zh: "F调圆号", en: "Hn. in F" },
            { k: "horn_eb", zh: "E♭圆号", en: "Hn. in Eb" },
            { k: "horn_e", zh: "E调圆号", en: "Hn. in E" },
            { k: "horn_d", zh: "D调圆号", en: "Hn. in D" },
            { k: "horn_g", zh: "G调圆号", en: "Hn. in G" },
            { k: "horn_bb_alto", zh: "高音B♭圆号", en: "Hn. Bb Alto" },
            { k: "horn_bb_basso", zh: "低音B♭圆号", en: "Hn. Bb Basso" },
            { k: "horn_c", zh: "C调圆号", en: "Hn. in C" },
            { k: "trumpet_c", zh: "C调小号", en: "Tpt. in C" },
            { k: "trumpet_bb", zh: "B♭小号", en: "Tpt. in Bb" },
            { k: "trumpet_d", zh: "D调小号", en: "Tpt. in D" },
            { k: "trumpet_eb", zh: "E♭小号", en: "Tpt. in Eb" },
            { k: "trumpet_e", zh: "E调小号", en: "Tpt. in E" },
            { k: "trumpet_f", zh: "F调小号", en: "Tpt. in F" },
            { k: "trumpet_a", zh: "A调小号", en: "Tpt. in A" },
            { k: "cor_anglais", zh: "英国管(F)", en: "Cor Anglais" },
            { k: "oboe", zh: "双簧管(C)", en: "Oboe (C)" }
        ]
        for (var i = 0; i < all.length; ++i) {
            if (all[i].k === k) return mode2Root.studio.tr(all[i].zh, all[i].en)
        }
        return String(k || "")
    }
    function normPartLabel(s) {
        return String(s || "").trim().replace(/\u266d/g, "b").replace(/\u266f/g, "#").replace(/\u266e/g, "").toLowerCase().replace(/\s+/g, " ")
    }
    function quickPartSelector(item, idx) {
        var pid = (item && item.partId) ? String(item.partId) : ("P" + (idx + 1))
        var nm = (item && item.name) ? String(item.name).trim() : ""
        var ab = (item && item.abbr) ? String(item.abbr).trim() : ""
        if (nm.length === 0) return ab.length > 0 ? ("name:" + ab) : ("id:" + pid)
        var norm = normPartLabel(nm)
        var normAb = ab.length > 0 ? normPartLabel(ab) : ""
        var plist = mode2Root.studio.controller.partsList
        var count = 0
        var collidesWithOtherId = false
        var abCount = 0
        var abCollidesWithOtherId = false
        for (var i = 0; i < plist.length; ++i) {
            var pnm = (plist[i] && plist[i].name) ? normPartLabel(plist[i].name) : ""
            var pab = (plist[i] && plist[i].abbr) ? normPartLabel(plist[i].abbr) : ""
            if (pnm === norm) count++
            if (normAb.length > 0 && (pab === normAb || pnm === normAb)) abCount++
            var otherPid = (plist[i] && plist[i].partId) ? String(plist[i].partId).trim() : ("P" + (i + 1))
            if (i !== idx && normPartLabel(otherPid) === norm) collidesWithOtherId = true
            if (i !== idx && normAb.length > 0 && normPartLabel(otherPid) === normAb) abCollidesWithOtherId = true
        }
        if (count === 1 && !collidesWithOtherId) return "name:" + nm
        // B9-03a.1: When duplicate part names exist (e.g. Horn / Horn) but abbreviations are unique (Hn. I / Hn. II), prefer unique abbr!
        if (normAb.length > 0 && abCount === 1 && !abCollidesWithOtherId) return "name:" + ab
        return "id:" + pid + ";name=" + nm
    }

    contentWidth: width
    contentHeight: smCol.implicitHeight + 24
    clip: true
    boundsBehavior: Flickable.StopAtBounds
    QQC.ScrollBar.vertical: QQC.ScrollBar { policy: QQC.ScrollBar.AsNeeded }

    ColumnLayout {
        id: smCol
        objectName: "splitColumn"
        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
        anchors.margins: 12; spacing: 12

        // Split Card
        Rectangle {
            visible: !mode2Root.studio.showLibrarianTab
            Layout.fillWidth: true
            implicitHeight: spIn.implicitHeight + 24
            radius: 8; color: mode2Root.studio.cardBg; border.width: 1; border.color: mode2Root.studio.lineCol

            ColumnLayout {
                id: spIn
                anchors.fill: parent; anchors.margins: 12; spacing: 9

                Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; text: mode2Root.studio.tr("总谱拆分谱（支持 .mscz / MusicXML）", "Split Full Score (.mscz / XML)"); font.family: mode2Root.studio.uiFont; font.pixelSize: 14; font.bold: true; color: mode2Root.studio.textPrimary }
                GracefulMelodyStudioCheckBox { studio: mode2Root.studio; id: dvChk; Layout.fillWidth: true; enabled: !mode2Root.studio.controller.sidecarBusy; objectName: "dvChk"; text: mode2Root.studio.tr("拆分 div. 双声部", "Split divisi"); onClicked: { checked = !checked; mode2Root.studio.controller.invalidateSplitOptions() } }
                GracefulMelodyStudioCheckBox { studio: mode2Root.studio; id: mrChk; Layout.fillWidth: true; enabled: !mode2Root.studio.controller.sidecarBusy; objectName: "mrChk"; text: mode2Root.studio.tr("智能合并多小节休止符", "Auto multi-measure rests"); checked: true; onClicked: { checked = !checked; mode2Root.studio.controller.invalidateSplitOptions() } }
                GracefulMelodyStudioCheckBox { studio: mode2Root.studio; id: ptChk; Layout.fillWidth: true; enabled: !mode2Root.studio.controller.sidecarBusy; objectName: "ptChk"; text: mode2Root.studio.tr("智能翻谱点优化（优先在休止处换页）", "Optimize orchestral page turns at rests"); checked: true; onClicked: { checked = !checked; mode2Root.studio.controller.invalidateSplitOptions() } }
                GracefulMelodyStudioCheckBox { studio: mode2Root.studio; id: duplexChk; Layout.fillWidth: true; enabled: !mode2Root.studio.controller.sidecarBusy && ptChk.checked; objectName: "duplexChk"; text: mode2Root.studio.tr("双面谱册翻页优化（仅在奇数页底）", "Duplex recto-only page turns"); checked: false; onClicked: { checked = !checked; mode2Root.studio.controller.invalidateSplitOptions() } }
                GracefulMelodyStudioCheckBox { studio: mode2Root.studio; id: cueChk; Layout.fillWidth: true; enabled: !mode2Root.studio.controller.sidecarBusy; objectName: "cueChk"; text: mode2Root.studio.tr("自动生成长休止移调提示音 (Cue Notes)", "Auto-generate transposed Cue Notes"); checked: false; onClicked: { checked = !checked; mode2Root.studio.controller.invalidateSplitOptions() } }

                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Rectangle {
                        Layout.fillWidth: true; height: 34; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: spCma.containsMouse ? mode2Root.studio.accentHover : mode2Root.studio.accentCol
                        Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("拆分当前总谱", "Split Current"); font.family: mode2Root.studio.uiFont; font.pixelSize: 13; font.bold: true; color: "#FFFFFF" }
                        MouseArea { id: spCma; objectName: "splitCurrent"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runSplitCurrentScore(dvChk.checked, mrChk.checked, ptChk.checked, cueChk.checked, duplexChk.checked) }
                    }
                    Rectangle {
                        Layout.fillWidth: true; height: 34; radius: 6
                        opacity: !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: spFma.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("选外部总谱…", "Pick Score…"); font.family: mode2Root.studio.uiFont; font.pixelSize: 13; color: mode2Root.studio.textPrimary }
                        MouseArea {
                            id: spFma; objectName: "spFma"; anchors.fill: parent; hoverEnabled: true; enabled: !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                var p = mode2Root.studio.controller.pickLocalFile(mode2Root.studio.tr("选择待拆分总谱", "Select Full Score"), "Scores (*.musicxml *.xml *.mxl *.mscz *.mscx)")
                                if (p.length > 0) mode2Root.studio.controller.runSplitScore(p, dvChk.checked, mrChk.checked, ptChk.checked, cueChk.checked, duplexChk.checked)
                            }
                        }
                    }
                }

                // Batch Export ALL Split Parts to A4 Print PDF!
                Rectangle {
                    visible: mode2Root.studio.controller.splitPartItems.length > 0
                    Layout.fillWidth: true; height: 36; radius: 6
                    opacity: !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.5
                    color: batPdfMa.containsMouse ? "#2E7D54" : "#246644"
                    Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.trFmt("批量导出 %1 份分谱 PDF", "Export %1 Parts (PDF)", [mode2Root.studio.controller.splitPartItems.length]); font.family: mode2Root.studio.uiFont; font.pixelSize: 13; font.bold: true; color: "#FFFFFF" }
                    MouseArea { id: batPdfMa; objectName: "batPdfMa"; anchors.fill: parent; hoverEnabled: true; enabled: !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.batchExportSplitPartsPdf() }
                }

                // Secondary Batch Export (.mscz) + Open Parts Folder
                RowLayout {
                    visible: mode2Root.studio.controller.splitPartItems.length > 0
                    Layout.fillWidth: true; spacing: 6
                    Rectangle {
                        Layout.fillWidth: true; height: 32; radius: 6
                        opacity: !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.5
                        color: batMsczMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg
                        border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("批量导出 .mscz", "Export .mscz"); font.family: mode2Root.studio.uiFont; font.pixelSize: 12; font.bold: true; color: mode2Root.studio.textPrimary }
                        MouseArea { id: batMsczMa; objectName: "batMsczMa"; anchors.fill: parent; hoverEnabled: true; enabled: !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.batchExportSplitPartsMscz() }
                    }
                    Rectangle {
                        visible: mode2Root.studio.controller.splitPartsDir.length > 0
                        Layout.fillWidth: true; height: 32; radius: 6
                        color: openDirMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg
                        border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("打开分谱目录", "Open Parts Folder"); font.family: mode2Root.studio.uiFont; font.pixelSize: 12; color: mode2Root.studio.textPrimary }
                        MouseArea { id: openDirMa; objectName: "openDirMa"; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.openSplitPartsFolder() }
                    }
                }

                // Clickable Split Parts List (click opens straight in center 60fps canvas!)
                Repeater {
                    model: mode2Root.studio.controller.splitPartItems
                    delegate: Rectangle {
                        id: spRow
                        required property int index
                        required property var modelData
                        Layout.fillWidth: true; height: 42; radius: 6
                        color: mode2Root.studio.fieldBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        RowLayout {
                            anchors.fill: parent; anchors.leftMargin: 10; anchors.rightMargin: 8; spacing: 6
                            Text { Layout.fillWidth: true; text: mode2Root.studio.trFmt("%1 (%2小节)", "%1 (%2 bars)", [spRow.modelData.partName, spRow.modelData.measureCount]); font.family: mode2Root.studio.uiFont; font.pixelSize: 13; font.bold: true; color: mode2Root.studio.textPrimary; elide: Text.ElideRight }
                            Rectangle {
                                implicitWidth: 68; height: 26; radius: 4; color: mode2Root.studio.accentCol
                                Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("画布预览", "Open"); font.family: mode2Root.studio.uiFont; font.pixelSize: 12; color: "#FFFFFF" }
                                MouseArea { objectName: "openSplit_" + spRow.index; anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.openScoreFile(spRow.modelData.localPath) }
                            }
                        }
                    }
                }
            }
        }

        // Merge Card
        Rectangle {
            visible: !mode2Root.studio.showLibrarianTab
            Layout.fillWidth: true
            implicitHeight: mgIn.implicitHeight + 24
            radius: 8; color: mode2Root.studio.cardBg; border.width: 1; border.color: mode2Root.studio.lineCol

            ColumnLayout {
                id: mgIn
                anchors.fill: parent; anchors.margins: 12; spacing: 9

                Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; text: mode2Root.studio.tr("分谱合总谱（交响标准排序）", "Merge Parts into Score"); font.family: mode2Root.studio.uiFont; font.pixelSize: 14; font.bold: true; color: mode2Root.studio.textPrimary }
                QQC.TextField {
                    id: mgTitle; enabled: !mode2Root.studio.controller.sidecarBusy; objectName: "mgTitle"; Layout.fillWidth: true; height: 34
                    text: mode2Root.studio.tr("交响合谱总谱", "Merged Full Score")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 13; color: mode2Root.studio.textPrimary
                    background: Rectangle { color: mode2Root.studio.fieldBg; radius: 6; border.width: 1; border.color: mgTitle.activeFocus ? mode2Root.studio.accentCol : mode2Root.studio.lineCol }
                    onAccepted: mode2Root.studio.releaseEditorFocus()
                    Keys.onEscapePressed: mode2Root.studio.releaseEditorFocus()
                }
                GracefulMelodyStudioCheckBox { studio: mode2Root.studio; id: osChk; Layout.fillWidth: true; enabled: !mode2Root.studio.controller.sidecarBusy; objectName: "osChk"; text: mode2Root.studio.tr("按标准交响乐团声部顺序排列", "Standard orchestral order"); checked: true; onClicked: checked = !checked }
                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Rectangle {
                        Layout.fillWidth: true; height: 34; radius: 6
                        color: pkMgMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.trFmt("选择多份分谱 (%1)", "Pick Parts (%1)", [mode2Root.studio.mergeFiles.length]); font.family: mode2Root.studio.uiFont; font.pixelSize: 13; color: mode2Root.studio.textPrimary }
                        MouseArea {
                            id: pkMgMa; enabled: !mode2Root.studio.controller.sidecarBusy; objectName: "pkMgMa"; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                var fs = mode2Root.studio.controller.pickLocalFiles(mode2Root.studio.tr("选择多份分谱（支持 .mscz / MusicXML）", "Select Parts (.mscz / MusicXML)"), "Scores (*.musicxml *.xml *.mxl *.mscz *.mscx)")
                                if (fs.length > 0) mode2Root.studio.mergeFiles = fs
                            }
                        }
                    }
                    Rectangle {
                        Layout.fillWidth: true; height: 34; radius: 6
                        opacity: mode2Root.studio.mergeFiles.length >= 2 && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: goMgMa.containsMouse ? mode2Root.studio.accentHover : mode2Root.studio.accentCol
                        Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("合并并打开", "Merge & Open"); font.family: mode2Root.studio.uiFont; font.pixelSize: 13; font.bold: true; color: "#FFFFFF" }
                        MouseArea { id: goMgMa; objectName: "goMgMa"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.mergeFiles.length >= 2 && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runMergeParts(mode2Root.studio.mergeFiles, mgTitle.text, osChk.checked) }
                    }
                }

                // Show picked merge files list with Clear button
                ColumnLayout {
                    visible: mode2Root.studio.mergeFiles.length > 0
                    Layout.fillWidth: true; spacing: 4
                    RowLayout {
                        Layout.fillWidth: true
                        Text { Layout.fillWidth: true; text: mode2Root.studio.trFmt("已选 %1 份分谱：", "%1 parts queued:", [mode2Root.studio.mergeFiles.length]); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.textSecondary }
                        Text {
                            text: mode2Root.studio.tr("清空", "Clear")
                            font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.accentCol
                            MouseArea { objectName: "clearMerge"; enabled: !mode2Root.studio.controller.sidecarBusy; anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.mergeFiles = [] }
                        }
                    }
                    Repeater {
                        model: mode2Root.studio.mergeFiles
                        delegate: RowLayout {
                            id: mergeRow
                            required property int index
                            required property string modelData
                            Layout.fillWidth: true
                            Text {
                                Layout.fillWidth: true
                                text: (mergeRow.index + 1) + ". " + mergeRow.modelData.replace(/^.*[\\\/]/, "")
                                font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.textPrimary; elide: Text.ElideMiddle
                                QQC.ToolTip.visible: fileHover.hovered
                                QQC.ToolTip.text: mergeRow.modelData
                                HoverHandler { id: fileHover }
                            }
                            QQC.ToolButton {
                                objectName: "removeMerge_" + mergeRow.index
                                text: mode2Root.studio.tr("移除", "Remove")
                                enabled: !mode2Root.studio.controller.sidecarBusy
                                onClicked: {
                                    const remaining = mode2Root.studio.mergeFiles.slice()
                                    remaining.splice(mergeRow.index, 1)
                                    mode2Root.studio.mergeFiles = remaining
                                }
                            }
                        }
                    }
                }
            }
        }

        // Card 3: One-Click Orchestral Cue Notes on Active Full Score
        Rectangle {
            visible: !mode2Root.studio.showLibrarianTab
            Layout.fillWidth: true
            implicitHeight: cueCardIn.implicitHeight + 22
            radius: 8; color: mode2Root.studio.cardBg; border.width: 1; border.color: mode2Root.studio.lineCol

            ColumnLayout {
                id: cueCardIn
                anchors.fill: parent; anchors.margins: 12; spacing: 8

                Text { Layout.fillWidth: true; wrapMode: Text.WordWrap;
                    text: mode2Root.studio.tr("交响长休止提示音 (Cue Notes)", "Orchestral Cue Notes")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 14; font.bold: true; color: mode2Root.studio.textPrimary
                }
                Text {
                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                    text: mode2Root.studio.tr("在 ≥8 小节长休止重入前 2 小节，自动从活跃主奏声部按实音移调写入 70% 小音符提示音。", "Auto-inserts 2-bar sounding-accurate 70% cue notes from the leading active voice before >=8-bar re-entries.")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 12; color: mode2Root.studio.textSecondary
                }
                GracefulMelodyStudioCheckBox {
                    studio: mode2Root.studio; objectName: "cueAllowClefChk"; Layout.fillWidth: true
                    enabled: !mode2Root.studio.controller.sidecarBusy
                    checked: mode2Root.studio.controller.cueAllowClef
                    text: mode2Root.studio.tr("跨音区自动插提示谱号并在进入前还原 (G2/C3/F4)", "Auto-insert & restore cue clef across registers (G2/C3/F4)")
                    onClicked: mode2Root.studio.controller.cueAllowClef = !mode2Root.studio.controller.cueAllowClef
                }
                GracefulMelodyStudioCheckBox {
                    studio: mode2Root.studio; objectName: "cueIncludePercChk"; Layout.fillWidth: true
                    enabled: !mode2Root.studio.controller.sidecarBusy
                    checked: mode2Root.studio.controller.cueIncludePercussion
                    text: mode2Root.studio.tr("同时为无音高打击乐声部插入高音谱号提示音", "Also insert G2 cues into unpitched percussion parts")
                    onClicked: mode2Root.studio.controller.cueIncludePercussion = !mode2Root.studio.controller.cueIncludePercussion
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Rectangle {
                        Layout.fillWidth: true; height: 34; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && mode2Root.studio.controller.partsList.length >= 2 && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: genCueMa.containsMouse ? mode2Root.studio.accentHover : mode2Root.studio.accentCol
                        Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("生成提示音", "Generate Cues"); font.family: mode2Root.studio.uiFont; font.pixelSize: 13; font.bold: true; color: "#FFFFFF" }
                        MouseArea {
                            id: genCueMa; objectName: "genCueNotes"
                            anchors.fill: parent; hoverEnabled: true
                            enabled: mode2Root.studio.controller.hasScore && mode2Root.studio.controller.partsList.length >= 2 && !mode2Root.studio.controller.sidecarBusy
                            cursorShape: Qt.PointingHandCursor
                            onClicked: mode2Root.studio.controller.runCueNotesOnCurrent("generate", 8, 2, !mode2Root.studio.controller.preferSaveAsCopy, mode2Root.studio.controller.cueAllowClef, mode2Root.studio.controller.cueIncludePercussion)
                        }
                    }
                    Rectangle {
                        Layout.fillWidth: true; height: 34; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: stpCueMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg
                        border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("清除全部提示音", "Strip Cues"); font.family: mode2Root.studio.uiFont; font.pixelSize: 13; color: mode2Root.studio.textPrimary }
                        MouseArea {
                            id: stpCueMa; objectName: "stripCueNotes"
                            anchors.fill: parent; hoverEnabled: true
                            enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy
                            cursorShape: Qt.PointingHandCursor
                            onClicked: mode2Root.studio.controller.runCueNotesOnCurrent("strip", 8, 2, !mode2Root.studio.controller.preferSaveAsCopy)
                        }
                    }
                }
            }
        }

        // =================================================
        // v0.7.0–v0.9.0 ORCHESTRAL LIBRARIAN & CONCERTMASTER DESK
        // =================================================

        // In-Place Mutation Mode Strip (v0.9.0: default in-place + Ctrl+Z undo)
        Rectangle {
            visible: mode2Root.studio.showLibrarianTab
            Layout.fillWidth: true
            implicitHeight: inPlaceRow.implicitHeight + 14
            radius: 7; color: mode2Root.studio.fieldBg; border.width: 1; border.color: mode2Root.studio.lineCol
            RowLayout {
                id: inPlaceRow
                anchors.fill: parent; anchors.margins: 7; spacing: 6
                GracefulMelodyStudioCheckBox { studio: mode2Root.studio;
                    id: inPlaceModeChk; objectName: "inPlaceModeChk"
                    Layout.fillWidth: true; Layout.minimumWidth: 0
                    enabled: !mode2Root.studio.controller.sidecarBusy
                    checked: !mode2Root.studio.controller.preferSaveAsCopy
                    text: mode2Root.studio.tr("原位更新当前乐谱（可撤销；取消则另存副本）", "Edit in-place (undoable; uncheck for new copy)")
                    onClicked: mode2Root.studio.controller.preferSaveAsCopy = !mode2Root.studio.controller.preferSaveAsCopy
                }
            }
        }

        // v0.9.1 Top Tier Switcher: Daily Rehearsal (4) vs Publishing & Prep (4) — zero scrolling!
        RowLayout {
            visible: mode2Root.studio.showLibrarianTab
            Layout.fillWidth: true
            spacing: 6

            Rectangle {
                Layout.fillWidth: true; height: 30; radius: 6
                color: !mode2Root.studio.showPublishingTools ? mode2Root.studio.chipActiveBg : (rehGrpMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg)
                border.width: 1; border.color: !mode2Root.studio.showPublishingTools ? mode2Root.studio.chipActiveBorder : mode2Root.studio.lineCol
                Text {
                    anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight
                    text: mode2Root.studio.tr("日常排练 (5)", "Rehearsal (5)")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 12; font.bold: !mode2Root.studio.showPublishingTools
                    color: !mode2Root.studio.showPublishingTools ? mode2Root.studio.chipActiveText : mode2Root.studio.textPrimary
                }
                MouseArea {
                    id: rehGrpMa; objectName: "librarianRehearsalGroupToggle"
                    anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                    onClicked: mode2Root.studio.showPublishingTools = false
                }
            }

            Rectangle {
                Layout.fillWidth: true; height: 30; radius: 6
                color: mode2Root.studio.showPublishingTools ? mode2Root.studio.chipActiveBg : (pubGrpMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg)
                border.width: 1; border.color: mode2Root.studio.showPublishingTools ? mode2Root.studio.chipActiveBorder : mode2Root.studio.lineCol
                Text {
                    anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight
                    text: mode2Root.studio.tr("出版与整理 (14)", "Publishing (14)")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 12; font.bold: mode2Root.studio.showPublishingTools
                    color: mode2Root.studio.showPublishingTools ? mode2Root.studio.chipActiveText : mode2Root.studio.textPrimary
                }
                MouseArea {
                    id: pubGrpMa; objectName: "librarianPublishingGroupToggle"
                    anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                    onClicked: mode2Root.studio.showPublishingTools = true
                }
            }
        }

        // v1.0.0-beta1 Publishing Sub-Category Quick-Filter Pills (zero-scroll Berlin Phil Librarian UX!)
        RowLayout {
            visible: mode2Root.studio.showLibrarianTab && mode2Root.studio.showPublishingTools
            Layout.fillWidth: true
            spacing: 4
            Repeater {
                model: [
                    { k: "all", obj: "pubFilterAll", zh: "全部 (14)", en: "All (14)" },
                    { k: "audit", obj: "pubFilterAudit", zh: "质检审计 (5)", en: "Audits (5)" },
                    { k: "layout", obj: "pubFilterLayout", zh: "排页拆并 (5)", en: "Layout (5)" },
                    { k: "archive", obj: "pubFilterArchive", zh: "归档批量 (4)", en: "Archive (4)" }
                ]
                delegate: Rectangle {
                    id: pubSubChip
                    required property var modelData
                    readonly property bool act: mode2Root.studio.publishingCategory === modelData.k
                    Layout.fillWidth: true; height: 24; radius: 5
                    color: act ? mode2Root.studio.chipActiveBg : (pubSubMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg)
                    border.width: 1; border.color: act ? mode2Root.studio.chipActiveBorder : mode2Root.studio.lineCol
                    Text {
                        anchors.centerIn: parent; width: parent.width - 6; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight
                        text: mode2Root.studio.tr(pubSubChip.modelData.zh, pubSubChip.modelData.en)
                        font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: pubSubChip.act
                        color: pubSubChip.act ? mode2Root.studio.chipActiveText : mode2Root.studio.textSecondary
                    }
                    MouseArea {
                        id: pubSubMa; objectName: pubSubChip.modelData.obj
                        anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                        onClicked: mode2Root.studio.publishingCategory = pubSubChip.modelData.k
                    }
                }
            }
        }

        // Pinned Active Publishing Presets Strip (keeps shared paper/roster/order visible across all 14 cards!)
        Rectangle {
            objectName: "publishingActivePresetStrip"
            visible: mode2Root.studio.showLibrarianTab && mode2Root.studio.showPublishingTools
            Layout.fillWidth: true
            implicitHeight: pubPresetRow.implicitHeight + 10
            radius: 6
            color: mode2Root.studio.fieldBg
            border.width: 1; border.color: mode2Root.studio.lineCol

            RowLayout {
                id: pubPresetRow
                anchors.fill: parent; anchors.leftMargin: 8; anchors.rightMargin: 8; anchors.topMargin: 5; anchors.bottomMargin: 5
                spacing: 6
                Text {
                    Layout.fillWidth: true
                    elide: Text.ElideRight
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 11
                    color: mode2Root.studio.textSecondary
                    text: {
                        const pMap = { a4: "A4", b4: "B4", concert_9x12: "9×12\"", symphony_10x13: "10×13\"" }
                        const rMap = { romantic_16_14_12_10_8: "16-14-12-10-8", classical_12_10_8_8_6: "12-10-8-8-6", chamber_single: (mode2Root.studio.tr("室内乐1x", "Chamber 1x")) }
                        const oMap = { philharmonic_full: (mode2Root.studio.tr("标准交响序", "Philharmonic")), chamber_strings_first: (mode2Root.studio.tr("弦乐优先", "Strings First")) }
                        const pLbl = pMap[mode2Root.studio.layoutPreset] || mode2Root.studio.layoutPreset
                        const rLbl = rMap[mode2Root.studio.deskRosterPreset] || mode2Root.studio.deskRosterPreset
                        const oLbl = oMap[mode2Root.studio.scoreOrderPreset] || mode2Root.studio.scoreOrderPreset
                        return (mode2Root.studio.tr("当前预设：", "Active: ")) + pLbl + " · " + rLbl + " · " + oLbl
                    }
                }
                Text {
                    visible: mode2Root.studio.publishingCategory !== "layout"
                    text: mode2Root.studio.tr("版式 ↗", "Layout ↗")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 10; font.bold: true
                    color: mode2Root.studio.accentCol
                    MouseArea {
                        objectName: "jumpToPresetLayoutBtn"
                        anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                        onClicked: mode2Root.studio.publishingCategory = "layout"
                    }
                }
                Text {
                    visible: mode2Root.studio.publishingCategory !== "archive"
                    text: mode2Root.studio.tr("编制 ↗", "Roster ↗")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 10; font.bold: true
                    color: mode2Root.studio.accentCol
                    MouseArea {
                        objectName: "jumpToPresetRosterBtn"
                        anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                        onClicked: mode2Root.studio.publishingCategory = "archive"
                    }
                }
            }
        }

        // Librarian Card 1: Score vs Part Errata Diff (Sounding Pitch)
        Rectangle {
            visible: mode2Root.studio.showLibrarianTab && !mode2Root.studio.showPublishingTools
            Layout.fillWidth: true
            implicitHeight: errataCardIn.implicitHeight + 22
            radius: 8; color: mode2Root.studio.cardBg; border.width: 1; border.color: mode2Root.studio.lineCol

            ColumnLayout {
                id: errataCardIn
                anchors.fill: parent; anchors.margins: 12; spacing: 8

                Text { Layout.fillWidth: true; wrapMode: Text.WordWrap;
                    text: mode2Root.studio.tr("总谱 vs 分谱实音勘误 (Errata Diff)", "Score vs Part Errata Diff")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 14; font.bold: true; color: mode2Root.studio.textPrimary
                }
                Text {
                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                    text: mode2Root.studio.tr("按实音比对总谱与乐手分谱，自动标出拍号与排练号、音高与节奏、力度与弓法差异。", "Compares the full score against a part at concert pitch, highlighting meter, rehearsal mark, pitch, rhythm, and bowing differences.")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 12; color: mode2Root.studio.textSecondary
                }

                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    QQC.TextField {
                        Layout.fillWidth: true; height: 32; readOnly: true
                        text: mode2Root.studio.errataPartPath.length > 0 ? mode2Root.studio.errataPartPath.replace(/^.*[\\\/]/, "") : ""
                        placeholderText: mode2Root.studio.tr("选择分谱 (.musicxml / .mxl)…", "Pick part (.musicxml / .mxl)…")
                        font.family: mode2Root.studio.uiFont; font.pixelSize: 12; color: mode2Root.studio.textPrimary; placeholderTextColor: mode2Root.studio.textSecondary
                        background: Rectangle { color: mode2Root.studio.fieldBg; radius: 6; border.width: 1; border.color: mode2Root.studio.lineCol }
                    }
                    Rectangle {
                        implicitWidth: 74; height: 32; radius: 6
                        opacity: !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: pkErrMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("选分谱…", "Pick…"); font.family: mode2Root.studio.uiFont; font.pixelSize: 12; color: mode2Root.studio.textPrimary }
                        MouseArea {
                            id: pkErrMa; objectName: "pickErrataPart"; anchors.fill: parent; enabled: !mode2Root.studio.controller.sidecarBusy; hoverEnabled: true; cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                            onClicked: {
                                var p = mode2Root.studio.controller.pickLocalFile(mode2Root.studio.tr("选择待核对的分谱文件", "Select Part MusicXML"), "MusicXML (*.musicxml *.xml *.mxl)")
                                if (p.length > 0) mode2Root.studio.errataPartPath = p
                            }
                        }
                    }
                }

                Flow {
                    visible: mode2Root.studio.controller.partsList.length > 1 && mode2Root.studio.controller.partsList.length <= 6
                    Layout.fillWidth: true; spacing: 5
                    opacity: !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.5
                    Rectangle {
                        implicitWidth: autoErrLbl.implicitWidth + 12; height: 24; radius: 5
                        color: mode2Root.studio.errataPartId === "" ? mode2Root.studio.chipActiveBg : (autoErrMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg)
                        border.width: 1; border.color: mode2Root.studio.errataPartId === "" ? mode2Root.studio.chipActiveBorder : mode2Root.studio.lineCol
                        Text { id: autoErrLbl; anchors.centerIn: parent; text: mode2Root.studio.tr("自动匹配声部", "Auto Match"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: mode2Root.studio.errataPartId === ""; color: mode2Root.studio.errataPartId === "" ? mode2Root.studio.chipActiveText : mode2Root.studio.textPrimary }
                        MouseArea { id: autoErrMa; anchors.fill: parent; enabled: !mode2Root.studio.controller.sidecarBusy; hoverEnabled: true; cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor; onClicked: mode2Root.studio.errataPartId = "" }
                    }
                    Repeater {
                        model: mode2Root.studio.controller.partsList
                        delegate: Rectangle {
                            id: epChip
                            required property var modelData
                            readonly property string pid: String(modelData.partId || ("P" + (Number(modelData.index) + 1)))
                            readonly property bool act: mode2Root.studio.errataPartId === pid
                            implicitWidth: Math.min(126, epLbl.implicitWidth + 12); height: 24; radius: 5
                            color: act ? mode2Root.studio.chipActiveBg : (epMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg)
                            border.width: 1; border.color: act ? mode2Root.studio.chipActiveBorder : mode2Root.studio.lineCol
                            Text { id: epLbl; anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: epChip.modelData.name; font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: epChip.act; color: epChip.act ? mode2Root.studio.chipActiveText : mode2Root.studio.textPrimary }
                            MouseArea { id: epMa; anchors.fill: parent; enabled: !mode2Root.studio.controller.sidecarBusy; hoverEnabled: true; cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor; onClicked: mode2Root.studio.errataPartId = epChip.pid }
                        }
                    }
                }
                GracefulMelodyStudioPartCombo {
            studio: mode2Root.studio
                    objectName: "partCombo_errata"
                    visible: mode2Root.studio.controller.partsList.length > 6
                    Accessible.name: mode2Root.studio.tr("选择勘误比对声部", "Select part for errata diff")
                    model: mode2Root.studio.allPartComboLabels(mode2Root.studio.tr("自动匹配声部", "Auto Match Part"))
                    targetIndex: {
                        if (mode2Root.studio.errataPartId === "") return 0
                        for (var i = 0; i < mode2Root.studio.controller.partsList.length; ++i) {
                            const p = mode2Root.studio.controller.partsList[i]
                            const pid = (p && p.partId) ? String(p.partId) : ("P" + (i + 1))
                            if (pid === mode2Root.studio.errataPartId) return i + 1
                        }
                        return 0
                    }
                    onActivated: function(idx) {
                        if (idx <= 0) { mode2Root.studio.errataPartId = ""; return }
                        const p = mode2Root.studio.controller.partsList[idx - 1]
                        mode2Root.studio.errataPartId = (p && p.partId) ? String(p.partId) : ("P" + idx)
                    }
                }

                Rectangle {
                    id: runErrBtn
                    Layout.fillWidth: true; height: 34; radius: 6
                    readonly property bool ready: mode2Root.studio.controller.hasScore && mode2Root.studio.errataPartPath.length > 0 && !mode2Root.studio.controller.sidecarBusy
                    opacity: ready ? 1.0 : 0.45
                    color: runErrMa.containsMouse ? mode2Root.studio.accentHover : mode2Root.studio.accentCol
                    scale: runErrMa.pressed && ready ? 0.97 : 1.0
                    Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }
                    Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("执行实音勘误比对", "Run Errata Diff"); font.family: mode2Root.studio.uiFont; font.pixelSize: 13; font.bold: true; color: "#FFFFFF" }
                    MouseArea {
                        id: runErrMa; objectName: "runErrataBtn"; anchors.fill: parent; hoverEnabled: true
                        enabled: runErrBtn.ready
                        cursorShape: Qt.PointingHandCursor
                        onClicked: mode2Root.studio.controller.runErrataDiffOnCurrent(mode2Root.studio.errataPartPath, mode2Root.studio.errataPartId)
                    }
                }

                // Errata summary pills + Export Markdown + Clickable measure rows
                ColumnLayout {
                    visible: mode2Root.studio.controller.errataReport.partId !== undefined
                    Layout.fillWidth: true; spacing: 6

                    RowLayout {
                        Layout.fillWidth: true; spacing: 5
                        Rectangle {
                            visible: Number(mode2Root.studio.controller.errataReport.totalCount || 0) === 0
                            implicitWidth: cleanErrTxt.implicitWidth + 12; height: 22; radius: 5
                            color: mode2Root.studio.okBg; border.width: 1; border.color: mode2Root.studio.okBorder
                            Text { id: cleanErrTxt; anchors.centerIn: parent; text: mode2Root.studio.tr("0 处差异 · 一致", "0 issues · Match"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.okText }
                        }
                        Rectangle {
                            visible: Number(mode2Root.studio.controller.errataReport.p0Count || 0) > 0
                            implicitWidth: p0Txt.implicitWidth + 10; height: 22; radius: 5
                            color: mode2Root.studio.chipActiveBg; border.width: 1; border.color: mode2Root.studio.chipActiveBorder
                            Text { id: p0Txt; anchors.centerIn: parent; text: "P0: " + Number(mode2Root.studio.controller.errataReport.p0Count || 0); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.chipActiveText }
                        }
                        Rectangle {
                            visible: Number(mode2Root.studio.controller.errataReport.p1Count || 0) > 0
                            implicitWidth: p1Txt.implicitWidth + 10; height: 22; radius: 5
                            color: mode2Root.studio.warnBg; border.width: 1; border.color: mode2Root.studio.warnBorder
                            Text { id: p1Txt; anchors.centerIn: parent; text: "P1: " + Number(mode2Root.studio.controller.errataReport.p1Count || 0); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.warnText }
                        }
                        Rectangle {
                            visible: Number(mode2Root.studio.controller.errataReport.p2Count || 0) > 0
                            implicitWidth: p2Txt.implicitWidth + 10; height: 22; radius: 5
                            color: mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                            Text { id: p2Txt; anchors.centerIn: parent; text: "P2: " + Number(mode2Root.studio.controller.errataReport.p2Count || 0); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.textSecondary }
                        }
                        Item { Layout.fillWidth: true }
                        Rectangle {
                            implicitWidth: expMdTxt.implicitWidth + 14; height: 24; radius: 5
                            opacity: !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                            color: expMdMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                            Text { id: expMdTxt; anchors.centerIn: parent; text: mode2Root.studio.tr("导出 .md", "Export .md"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.textPrimary }
                            MouseArea { id: expMdMa; objectName: "exportErrataMdBtn"; anchors.fill: parent; enabled: !mode2Root.studio.controller.sidecarBusy; hoverEnabled: true; cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor; onClicked: mode2Root.studio.controller.exportErrataMarkdown() }
                        }
                    }

                    Flickable {
                        visible: (mode2Root.studio.controller.errataReport.items || []).length > 0
                        Layout.fillWidth: true
                        Layout.preferredHeight: Math.min(170, errListCol.implicitHeight)
                        Layout.maximumHeight: 170
                        contentWidth: width
                        contentHeight: errListCol.implicitHeight
                        clip: true
                        boundsBehavior: Flickable.StopAtBounds
                        QQC.ScrollBar.vertical: QQC.ScrollBar { policy: QQC.ScrollBar.AsNeeded }

                        ColumnLayout {
                            id: errListCol
                            width: parent.width; spacing: 4
                            Repeater {
                                model: mode2Root.studio.controller.errataReport.items || []
                                delegate: Rectangle {
                                    id: errRow
                                    required property int index
                                    required property var modelData
                                    readonly property string sev: String(modelData.severity || "P2")
                                    readonly property string rawM: String(modelData.measure || "").trim()
                                    readonly property bool locatable: /^\d+$/.test(rawM)
                                    readonly property int barNum: locatable ? parseInt(rawM, 10) : -1
                                    Layout.fillWidth: true
                                    implicitHeight: errRowTxt.implicitHeight + 10
                                    radius: 5
                                    color: errRowMa.containsMouse && locatable ? mode2Root.studio.chipHover : mode2Root.studio.fieldBg
                                    border.width: 1
                                    border.color: sev === "P0" ? mode2Root.studio.chipActiveBorder : (sev === "P1" ? mode2Root.studio.warnBorder : mode2Root.studio.lineCol)

                                    Text {
                                        id: errRowTxt
                                        anchors.fill: parent; anchors.margins: 5
                                        textFormat: Text.PlainText
                                        text: "[" + errRow.sev + "] " + (errRow.modelData.measure === "ALL" ? (mode2Root.studio.tr("全曲", "All")) : ("m." + errRow.modelData.measure))
                                            + (errRow.modelData.beat && errRow.modelData.beat !== "-" ? (" b" + errRow.modelData.beat) : "")
                                            + " · " + errRow.modelData.message
                                        font.family: mode2Root.studio.uiFont; font.pixelSize: 11
                                        color: errRow.sev === "P0" ? mode2Root.studio.chipActiveText : mode2Root.studio.textPrimary
                                        wrapMode: Text.WordWrap
                                    }
                                    MouseArea {
                                        id: errRowMa
                                        objectName: "errataRow_" + errRow.index
                                        anchors.fill: parent; hoverEnabled: true
                                        enabled: errRow.locatable && !mode2Root.studio.controller.isNoteInput
                                        cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                                        onClicked: {
                                            mode2Root.studio.controller.jumpToMeasure(errRow.barNum, Number(mode2Root.studio.controller.errataReport.staffIndex || 0), false)
                                            mode2Root.studio.releaseEditorFocus()
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }

        // Librarian Card 1B (v0.9.2): Industrial Rehearsal Marks & Full-Orchestra Consistency Audit
        Rectangle {
            visible: mode2Root.studio.showLibrarianTab && !mode2Root.studio.showPublishingTools
            Layout.fillWidth: true
            implicitHeight: rehAuditCardIn.implicitHeight + 22
            radius: 8; color: mode2Root.studio.cardBg; border.width: 1; border.color: mode2Root.studio.lineCol

            ColumnLayout {
                id: rehAuditCardIn
                anchors.fill: parent; anchors.margins: 12; spacing: 8

                Text { Layout.fillWidth: true; wrapMode: Text.WordWrap;
                    text: mode2Root.studio.tr("全团排练号与结构一致核查", "Rehearsal Marks & Orchestra Consistency")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 14; font.bold: true; color: mode2Root.studio.textPrimary
                }
                Text {
                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                    text: mode2Root.studio.tr("按交响乐团出版标准重编排练号（支持跳过易混字母 I 或方框小节号），核查并同步各声部的拍号、排练号、反复、延长记号与速度。", "Re-letter rehearsal marks (skip-I or boxed bar numbers), audit all parts for meter, rehearsal, repeat, fermata, and tempo mismatches, and sync across parts.")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.textSecondary
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 5
                    Repeater {
                        model: [
                            { k: "letters_skip_i", zh: "跳 I 字母 (A..H,J)", en: "Skip-I (A..H,J)" },
                            { k: "measure_numbers", zh: "方框小节号 [17]", en: "Bar Numbers" },
                            { k: "numbers_seq", zh: "顺序号 1,2,3", en: "1, 2, 3" }
                        ]
                        delegate: Rectangle {
                            id: rsChip
                            required property var modelData
                            readonly property bool act: mode2Root.studio.rehearsalStyle === modelData.k
                            Layout.fillWidth: true; height: 26; radius: 5
                            color: act ? mode2Root.studio.chipActiveBg : (rsMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg)
                            border.width: 1; border.color: act ? mode2Root.studio.chipActiveBorder : mode2Root.studio.lineCol
                            Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr(rsChip.modelData.zh, rsChip.modelData.en); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: rsChip.act; color: rsChip.act ? mode2Root.studio.chipActiveText : mode2Root.studio.textPrimary }
                            MouseArea { id: rsMa; anchors.fill: parent; enabled: !mode2Root.studio.controller.sidecarBusy; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.rehearsalStyle = rsChip.modelData.k }
                        }
                    }
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Rectangle {
                        Layout.fillWidth: true; height: 30; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: renumMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("重编全团排练号", "Renumber Marks"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.textPrimary }
                        MouseArea { id: renumMa; objectName: "renumberRehearsalsBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runRenumberRehearsalsOnCurrent(mode2Root.studio.rehearsalStyle, "A", 0, !mode2Root.studio.controller.preferSaveAsCopy) }
                    }
                    Rectangle {
                        Layout.fillWidth: true; height: 30; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: audMa.containsMouse ? mode2Root.studio.chipActiveBg : mode2Root.studio.fieldBg; border.width: 1; border.color: mode2Root.studio.chipActiveBorder
                        Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("全团结构体检", "Audit Orchestra"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.chipActiveText }
                        MouseArea { id: audMa; objectName: "auditConsistencyBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runAuditScoreConsistencyOnCurrent() }
                    }
                    Rectangle {
                        Layout.fillWidth: true; height: 30; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: synMa.containsMouse ? mode2Root.studio.accentHover : mode2Root.studio.accentCol
                        Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("同步全团声部", "Sync All Parts"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: "#FFFFFF" }
                        MouseArea { id: synMa; objectName: "syncStructuralBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runSyncStructuralMarksOnCurrent(!mode2Root.studio.controller.preferSaveAsCopy) }
                    }
                }
                Rectangle {
                    visible: mode2Root.studio.controller.consistencyAudit && mode2Root.studio.controller.consistencyAudit.status !== undefined
                    Layout.fillWidth: true
                    implicitHeight: audResCol.implicitHeight + 12
                    radius: 6
                    color: mode2Root.studio.controller.consistencyAudit && mode2Root.studio.controller.consistencyAudit.status === "clean" ? mode2Root.studio.okBg : mode2Root.studio.warnBg
                    border.width: 1
                    border.color: mode2Root.studio.controller.consistencyAudit && mode2Root.studio.controller.consistencyAudit.status === "clean" ? mode2Root.studio.okBorder : mode2Root.studio.warnBorder
                    ColumnLayout {
                        id: audResCol
                        anchors.fill: parent; anchors.margins: 6; spacing: 3
                        Text {
                            Layout.fillWidth: true; wrapMode: Text.WordWrap
                            text: mode2Root.studio.controller.consistencyAudit ? (mode2Root.studio.zh ? String(mode2Root.studio.controller.consistencyAudit.summary_zh || "") : String(mode2Root.studio.controller.consistencyAudit.summary_en || "")) : ""
                            font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true
                            color: mode2Root.studio.controller.consistencyAudit && mode2Root.studio.controller.consistencyAudit.status === "clean" ? mode2Root.studio.okText : mode2Root.studio.warnText
                        }
                        Repeater {
                            model: (mode2Root.studio.controller.consistencyAudit && mode2Root.studio.controller.consistencyAudit.issues) ? mode2Root.studio.controller.consistencyAudit.issues.slice(0, 5) : []
                            delegate: Text {
                                required property var modelData
                                Layout.fillWidth: true; wrapMode: Text.WordWrap
                                textFormat: Text.PlainText
                                text: "[" + modelData.severity + "] " + modelData.part_name + " · " + modelData.detail
                                font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.textPrimary
                            }
                        }
                    }
                }
            }
        }

        // Librarian Card 2: Concertmaster Bowings Propagation
        Rectangle {
            visible: mode2Root.studio.showLibrarianTab && !mode2Root.studio.showPublishingTools
            Layout.fillWidth: true
            implicitHeight: bowCardIn.implicitHeight + 22
            radius: 8; color: mode2Root.studio.cardBg; border.width: 1; border.color: mode2Root.studio.lineCol

            ColumnLayout {
                id: bowCardIn
                anchors.fill: parent; anchors.margins: 12; spacing: 8

                Text {
                    text: mode2Root.studio.tr("首席弓法跨声部同步", "Concertmaster Bowings Propagation")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 14; font.bold: true; color: mode2Root.studio.textPrimary
                }
                Text {
                    visible: mode2Root.studio.controller.partsList.length < 2
                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                    text: mode2Root.studio.tr("载入至少 2 个声部的总谱后，可将首席弓法、奏法、指法与连线一键同步至其他声部。", "Open a multi-part score (>= 2 parts) to propagate concertmaster bowings across sections.")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 12; color: mode2Root.studio.textSecondary
                }

                ColumnLayout {
                    visible: mode2Root.studio.controller.partsList.length >= 2
                    Layout.fillWidth: true; spacing: 7

                    Text { text: mode2Root.studio.tr("源声部（首席）：", "Source Part (Principal):"); font.family: mode2Root.studio.uiFont; font.pixelSize: 12; font.bold: true; color: mode2Root.studio.textSecondary }
                    Flow {
                        visible: mode2Root.studio.controller.partsList.length <= 6
                        Layout.fillWidth: true; spacing: 5
                        opacity: !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.5
                        Repeater {
                            model: mode2Root.studio.controller.partsList
                            delegate: Rectangle {
                                id: bsChip
                                required property int index
                                required property var modelData
                                readonly property bool act: mode2Root.studio.bowingSourceIndex === index
                                implicitWidth: Math.min(126, bsLbl.implicitWidth + 12); height: 24; radius: 5
                                color: act ? mode2Root.studio.accentCol : (bsMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg)
                                border.width: 1; border.color: act ? mode2Root.studio.accentCol : mode2Root.studio.lineCol
                                Text { id: bsLbl; anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: bsChip.modelData.name; font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: bsChip.act; color: bsChip.act ? "#FFFFFF" : mode2Root.studio.textPrimary }
                                MouseArea {
                                    id: bsMa; objectName: "bowSrc_" + bsChip.index; anchors.fill: parent; enabled: !mode2Root.studio.controller.sidecarBusy; hoverEnabled: true; cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                                    onClicked: {
                                        mode2Root.studio.bowingSourceIndex = bsChip.index
                                        mode2Root.studio.bowingTargetIndices = mode2Root.studio.bowingTargetIndices.filter(function(i) { return i !== bsChip.index })
                                    }
                                }
                            }
                        }
                    }
                    GracefulMelodyStudioPartCombo {
            studio: mode2Root.studio
                        objectName: "partCombo_bowSrc"
                        visible: mode2Root.studio.controller.partsList.length > 6
                        Accessible.name: mode2Root.studio.tr("选择首席弓法源声部", "Select principal bowing source part")
                        model: mode2Root.studio.allPartComboLabels("")
                        targetIndex: Math.max(0, mode2Root.studio.bowingSourceIndex)
                        onActivated: function(idx) {
                            mode2Root.studio.bowingSourceIndex = idx
                            mode2Root.studio.bowingTargetIndices = mode2Root.studio.bowingTargetIndices.filter(function(i) { return i !== idx })
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true; spacing: 5
                        Text { Layout.fillWidth: true; text: mode2Root.studio.tr("目标声部（可多选）：", "Target Parts (Multi-select):"); font.family: mode2Root.studio.uiFont; font.pixelSize: 12; font.bold: true; color: mode2Root.studio.textSecondary }
                        Rectangle {
                            visible: mode2Root.studio.controller.partsList.length > 6
                            implicitWidth: bowStrGrpLbl.implicitWidth + 10; height: 21; radius: 4
                            color: bowStrGrpMa.containsMouse ? mode2Root.studio.chipActiveBg : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.chipActiveBorder
                            Text { id: bowStrGrpLbl; anchors.centerIn: parent; text: mode2Root.studio.tr("弦乐组", "Strings"); font.family: mode2Root.studio.uiFont; font.pixelSize: 10; font.bold: true; color: mode2Root.studio.chipActiveText }
                            MouseArea { id: bowStrGrpMa; objectName: "bowSelectStringsBtn"; anchors.fill: parent; enabled: !mode2Root.studio.controller.sidecarBusy; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.selectStringBowingTargets() }
                        }
                        Rectangle {
                            visible: mode2Root.studio.controller.partsList.length > 6 && mode2Root.studio.bowingTargetIndices.length > 0
                            implicitWidth: bowClrLbl.implicitWidth + 10; height: 21; radius: 4
                            color: bowClrMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                            Text { id: bowClrLbl; anchors.centerIn: parent; text: mode2Root.studio.tr("清空", "Clear"); font.family: mode2Root.studio.uiFont; font.pixelSize: 10; color: mode2Root.studio.textSecondary }
                            MouseArea { id: bowClrMa; anchors.fill: parent; enabled: !mode2Root.studio.controller.sidecarBusy; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.bowingTargetIndices = [] }
                        }
                    }
                    Flickable {
                        id: bowTgtFlick
                        Layout.fillWidth: true
                        Layout.preferredHeight: mode2Root.studio.controller.partsList.length > 6 ? Math.min(112, bowTgtFlow.implicitHeight + 4) : bowTgtFlow.implicitHeight
                        contentWidth: width
                        contentHeight: bowTgtFlow.implicitHeight
                        clip: true
                        interactive: mode2Root.studio.controller.partsList.length > 6 && bowTgtFlow.implicitHeight > 112
                        boundsBehavior: Flickable.StopAtBounds
                        onContentHeightChanged: if (contentHeight <= height && contentY !== 0) contentY = 0
                        onHeightChanged: if (contentHeight <= height && contentY !== 0) contentY = 0
                        QQC.ScrollBar.vertical: QQC.ScrollBar { policy: mode2Root.studio.controller.partsList.length > 6 && bowTgtFlow.implicitHeight > 112 ? QQC.ScrollBar.AsNeeded : QQC.ScrollBar.AlwaysOff }
                        Flow {
                            id: bowTgtFlow
                            width: parent.width
                            spacing: 5
                            opacity: !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.5
                            Repeater {
                                model: mode2Root.studio.controller.partsList
                                delegate: Rectangle {
                                    id: btChip
                                    required property int index
                                    required property var modelData
                                    visible: index !== mode2Root.studio.bowingSourceIndex
                                    readonly property bool act: mode2Root.studio.bowingTargetIndices.indexOf(index) >= 0
                                    implicitWidth: Math.min(126, btLbl.implicitWidth + 12); height: 24; radius: 5
                                    color: act ? mode2Root.studio.chipActiveBg : (btMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg)
                                    border.width: 1; border.color: act ? mode2Root.studio.chipActiveBorder : mode2Root.studio.lineCol
                                    Text { id: btLbl; anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: btChip.modelData.name; font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: btChip.act; color: btChip.act ? mode2Root.studio.chipActiveText : mode2Root.studio.textPrimary }
                                    MouseArea {
                                        id: btMa; objectName: "bowTgt_" + btChip.index; anchors.fill: parent; enabled: !mode2Root.studio.controller.sidecarBusy; hoverEnabled: true; cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                                        onClicked: {
                                            var next = mode2Root.studio.bowingTargetIndices.slice()
                                            var pos = next.indexOf(btChip.index)
                                            if (pos >= 0) next.splice(pos, 1)
                                            else next.push(btChip.index)
                                            mode2Root.studio.bowingTargetIndices = next
                                        }
                                    }
                                }
                            }
                        }
                    }

                    QQC.TextField {
                        id: bowingRangeInput; objectName: "bowingRangeInput"
                        enabled: !mode2Root.studio.controller.sidecarBusy
                        Layout.fillWidth: true; height: 32
                        placeholderText: mode2Root.studio.controller.selectionRangeLabel.length > 0
                            ? mode2Root.studio.trFmt("留空=%1，或填 1-32 / A-C", "Blank=%1, or 1-32", [mode2Root.studio.controller.selectionRangeLabel])
                            : (mode2Root.studio.tr("小节范围（留空=全曲，如 1-32 或 A-C）", "Bar range (blank=all, e.g. 1-32 or A-C)"))
                        font.family: mode2Root.studio.uiFont; font.pixelSize: 12; color: mode2Root.studio.textPrimary; placeholderTextColor: mode2Root.studio.textSecondary
                        background: Rectangle { color: mode2Root.studio.fieldBg; radius: 6; border.width: 1; border.color: bowingRangeInput.activeFocus ? mode2Root.studio.accentCol : mode2Root.studio.lineCol }
                        onAccepted: mode2Root.studio.releaseEditorFocus()
                        Keys.onEscapePressed: mode2Root.studio.releaseEditorFocus()
                    }

                    GridLayout {
                        Layout.fillWidth: true; columns: 2; rowSpacing: 5; columnSpacing: 8
                        GracefulMelodyStudioCheckBox { studio: mode2Root.studio; id: bowChk; enabled: !mode2Root.studio.controller.sidecarBusy; Layout.fillWidth: true; Layout.minimumWidth: 0; checked: true; text: mode2Root.studio.tr("弓法 (上/下弓)", "Bowings"); onClicked: checked = !checked }
                        GracefulMelodyStudioCheckBox { studio: mode2Root.studio; id: artChk; enabled: !mode2Root.studio.controller.sidecarBusy; Layout.fillWidth: true; Layout.minimumWidth: 0; checked: true; text: mode2Root.studio.tr("奏法 (跳/重/保持)", "Articulations"); onClicked: checked = !checked }
                        GracefulMelodyStudioCheckBox { studio: mode2Root.studio; id: slurChk; enabled: !mode2Root.studio.controller.sidecarBusy; Layout.fillWidth: true; Layout.minimumWidth: 0; checked: true; text: mode2Root.studio.tr("连线 (Slurs)", "Slurs"); onClicked: checked = !checked }
                        GracefulMelodyStudioCheckBox { studio: mode2Root.studio; id: fingChk; enabled: !mode2Root.studio.controller.sidecarBusy; Layout.fillWidth: true; Layout.minimumWidth: 0; checked: false; text: mode2Root.studio.tr("指法 (Fingerings)", "Fingerings"); onClicked: checked = !checked }
                    }
                    GracefulMelodyStudioCheckBox { studio: mode2Root.studio; id: bowLayerChk; enabled: !mode2Root.studio.controller.sidecarBusy; Layout.fillWidth: true; Layout.minimumWidth: 0; checked: true; text: mode2Root.studio.tr("写入可剥离排练铅笔层（蓝字，不改原典）", "Tag as removable Rehearsal Layer (blue)"); onClicked: { checked = !checked; if (checked) bowOverwriteChk.checked = false } }
                    GridLayout {
                        Layout.fillWidth: true; columns: 2; rowSpacing: 5; columnSpacing: 8
                        GracefulMelodyStudioCheckBox { studio: mode2Root.studio; id: bowOverwriteChk; objectName: "bowOverwriteChk"; enabled: !mode2Root.studio.controller.sidecarBusy; Layout.fillWidth: true; Layout.minimumWidth: 0; checked: false; text: mode2Root.studio.tr("覆盖原有弓法（直改原典）", "Overwrite existing (Urtext)"); onClicked: { checked = !checked; if (checked) bowLayerChk.checked = false } }
                        GracefulMelodyStudioCheckBox { studio: mode2Root.studio; id: bowRelaxDurChk; objectName: "bowRelaxDurChk"; enabled: !mode2Root.studio.controller.sidecarBusy; Layout.fillWidth: true; Layout.minimumWidth: 0; checked: false; text: mode2Root.studio.tr("跨节奏同步", "Relax rhythm"); onClicked: checked = !checked }
                    }

                    Rectangle {
                        id: propBowBtn
                        Layout.fillWidth: true; height: 34; radius: 6
                        readonly property bool ready: mode2Root.studio.controller.hasScore && mode2Root.studio.bowingTargetIndices.length > 0 && !mode2Root.studio.controller.sidecarBusy
                            && (bowChk.checked || artChk.checked || slurChk.checked || fingChk.checked)
                        opacity: ready ? 1.0 : 0.45
                        color: propBowMa.containsMouse ? mode2Root.studio.accentHover : mode2Root.studio.accentCol
                        scale: propBowMa.pressed && ready ? 0.97 : 1.0
                        Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }
                        Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.trFmt("同步弓法至 %1 个声部", "Propagate to %1 Parts", [mode2Root.studio.bowingTargetIndices.length]); font.family: mode2Root.studio.uiFont; font.pixelSize: 13; font.bold: true; color: "#FFFFFF" }
                        MouseArea {
                            id: propBowMa; objectName: "propagateBowingsBtn"; anchors.fill: parent; hoverEnabled: true
                            enabled: propBowBtn.ready
                            cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                            onClicked: {
                                var srcItem = mode2Root.studio.controller.partsList[mode2Root.studio.bowingSourceIndex]
                                var srcPid = srcItem && srcItem.partId ? String(srcItem.partId) : ("P" + (mode2Root.studio.bowingSourceIndex + 1))
                                var tgts = mode2Root.studio.bowingTargetIndices.map(function(i) {
                                    var it = mode2Root.studio.controller.partsList[i]
                                    return it && it.partId ? String(it.partId) : ("P" + (i + 1))
                                })
                                mode2Root.studio.controller.runPropagateBowingsOnCurrent(srcPid, tgts, bowingRangeInput.text, bowChk.checked, artChk.checked, fingChk.checked, slurChk.checked, bowLayerChk.checked, true, bowOverwriteChk.checked, !bowRelaxDurChk.checked)
                                mode2Root.studio.releaseEditorFocus()
                            }
                        }
                    }
                }
            }
        }

        // Librarian Card 3: Vi-de Cut (Mark or Excise Performing Copy)
        Rectangle {
            visible: mode2Root.studio.showLibrarianTab && !mode2Root.studio.showPublishingTools
            Layout.fillWidth: true
            implicitHeight: videCardIn.implicitHeight + 22
            radius: 8; color: mode2Root.studio.cardBg; border.width: 1; border.color: mode2Root.studio.lineCol

            ColumnLayout {
                id: videCardIn
                anchors.fill: parent; anchors.margins: 12; spacing: 8

                Text { Layout.fillWidth: true; wrapMode: Text.WordWrap;
                    text: mode2Root.studio.tr("演出删节 (Vi–de Cut)", "Performance Cut (Vi–de)")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 14; font.bold: true; color: mode2Root.studio.textPrimary
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    QQC.TextField {
                        id: videRangeInput; objectName: "videRangeInput"
                        enabled: !mode2Root.studio.controller.sidecarBusy
                        Layout.fillWidth: true; height: 32
                        placeholderText: mode2Root.studio.controller.selectionRangeLabel.length > 0
                            ? mode2Root.studio.trFmt("留空=%1，或填 25-40", "Blank=%1, or 25-40", [mode2Root.studio.controller.selectionRangeLabel])
                            : (mode2Root.studio.tr("删节区间（如 25-40 或 B-C）", "Cut range (e.g. 25-40 or B-C)"))
                        font.family: mode2Root.studio.uiFont; font.pixelSize: 12; color: mode2Root.studio.textPrimary; placeholderTextColor: mode2Root.studio.textSecondary
                        background: Rectangle { color: mode2Root.studio.fieldBg; radius: 6; border.width: 1; border.color: videRangeInput.activeFocus ? mode2Root.studio.accentCol : mode2Root.studio.lineCol }
                        onAccepted: mode2Root.studio.releaseEditorFocus()
                        Keys.onEscapePressed: mode2Root.studio.releaseEditorFocus()
                    }
                    QQC.TextField {
                        id: videCutIdInput; objectName: "videCutIdInput"
                        enabled: !mode2Root.studio.controller.sidecarBusy
                        Layout.preferredWidth: 56; height: 32
                        text: "1"
                        placeholderText: "ID"
                        font.family: mode2Root.studio.uiFont; font.pixelSize: 12; color: mode2Root.studio.textPrimary
                        horizontalAlignment: Text.AlignHCenter
                        background: Rectangle { color: mode2Root.studio.fieldBg; radius: 6; border.width: 1; border.color: videCutIdInput.activeFocus ? mode2Root.studio.accentCol : mode2Root.studio.lineCol }
                        onAccepted: mode2Root.studio.releaseEditorFocus()
                        Keys.onEscapePressed: mode2Root.studio.releaseEditorFocus()
                    }
                }

                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    opacity: !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.5
                    Rectangle {
                        id: vmMarkChip
                        Layout.fillWidth: true; height: 28; radius: 6
                        readonly property bool act: mode2Root.studio.videMode === "mark"
                        color: act ? mode2Root.studio.chipActiveBg : (vm1Ma.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg)
                        border.width: 1; border.color: act ? mode2Root.studio.chipActiveBorder : mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("仅标 Vi–de", "Mark Vi–de"); font.family: mode2Root.studio.uiFont; font.pixelSize: 12; font.bold: vmMarkChip.act; color: vmMarkChip.act ? mode2Root.studio.chipActiveText : mode2Root.studio.textPrimary }
                        MouseArea { id: vm1Ma; objectName: "videModeMark"; anchors.fill: parent; enabled: !mode2Root.studio.controller.sidecarBusy; hoverEnabled: true; cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor; onClicked: mode2Root.studio.videMode = "mark" }
                    }
                    Rectangle {
                        id: vmExciseChip
                        Layout.fillWidth: true; height: 28; radius: 6
                        readonly property bool act: mode2Root.studio.videMode === "excise"
                        color: act ? mode2Root.studio.chipActiveBg : (vm2Ma.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg)
                        border.width: 1; border.color: act ? mode2Root.studio.chipActiveBorder : mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("切除演出稿", "Excise Copy"); font.family: mode2Root.studio.uiFont; font.pixelSize: 12; font.bold: vmExciseChip.act; color: vmExciseChip.act ? mode2Root.studio.chipActiveText : mode2Root.studio.textPrimary }
                        MouseArea { id: vm2Ma; objectName: "videModeExcise"; anchors.fill: parent; enabled: !mode2Root.studio.controller.sidecarBusy; hoverEnabled: true; cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor; onClicked: mode2Root.studio.videMode = "excise" }
                    }
                }

                GracefulMelodyStudioCheckBox { studio: mode2Root.studio;
                    id: videPreserveChk
                    enabled: !mode2Root.studio.controller.sidecarBusy
                    visible: mode2Root.studio.videMode === "excise"
                    Layout.fillWidth: true; Layout.minimumWidth: 0; checked: true
                    text: mode2Root.studio.tr("保留原小节编号并继承拍号/调号/谱号", "Preserve original bar numbers & carry attributes")
                    onClicked: checked = !checked
                }

                Rectangle {
                    Layout.fillWidth: true; height: 34; radius: 6
                    readonly property bool ready: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy && (videRangeInput.text.trim().length > 0 || mode2Root.studio.controller.selectionRangeLabel.length > 0)
                    opacity: ready ? 1.0 : 0.45
                    color: videGoMa.containsMouse ? mode2Root.studio.accentHover : mode2Root.studio.accentCol
                    scale: videGoMa.pressed && ready ? 0.97 : 1.0
                    Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }
                    Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.videMode === "excise" ? (mode2Root.studio.tr("生成删节演出稿", "Generate Excised Copy")) : (mode2Root.studio.tr("写入 Vi–de 删节标记", "Apply Vi–de Markers")); font.family: mode2Root.studio.uiFont; font.pixelSize: 13; font.bold: true; color: "#FFFFFF" }
                    MouseArea {
                        id: videGoMa; objectName: "applyVideCutBtn"; anchors.fill: parent; hoverEnabled: true
                        enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy && (videRangeInput.text.trim().length > 0 || mode2Root.studio.controller.selectionRangeLabel.length > 0)
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            mode2Root.studio.controller.runVideCutOnCurrent(videRangeInput.text, mode2Root.studio.videMode, videCutIdInput.text, videPreserveChk.checked)
                            mode2Root.studio.releaseEditorFocus()
                        }
                    }
                }
            }
        }

        // Librarian Card 4: Non-Destructive Rehearsal Pencil Layer <-> Urtext
        Rectangle {
            visible: mode2Root.studio.showLibrarianTab && !mode2Root.studio.showPublishingTools
            Layout.fillWidth: true
            implicitHeight: rehCardIn.implicitHeight + 22
            radius: 8; color: mode2Root.studio.cardBg; border.width: 1; border.color: mode2Root.studio.lineCol

            ColumnLayout {
                id: rehCardIn
                anchors.fill: parent; anchors.margins: 12; spacing: 8

                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Text {
                        Layout.fillWidth: true
                        text: mode2Root.studio.tr("排练铅笔层 ↔ 原典版 (Urtext)", "Rehearsal Layer ↔ Urtext")
                        font.family: mode2Root.studio.uiFont; font.pixelSize: 14; font.bold: true; color: mode2Root.studio.textPrimary
                        elide: Text.ElideRight
                    }
                    Rectangle {
                        visible: mode2Root.studio.controller.rehearsalLayerCount >= 0
                        implicitWidth: rehCntLbl.implicitWidth + 12; height: 22; radius: 5
                        color: mode2Root.studio.controller.rehearsalLayerCount > 0 ? mode2Root.studio.chipActiveBg : mode2Root.studio.okBg
                        border.width: 1; border.color: mode2Root.studio.controller.rehearsalLayerCount > 0 ? mode2Root.studio.chipActiveBorder : mode2Root.studio.okBorder
                        Text {
                            id: rehCntLbl; anchors.centerIn: parent
                            text: mode2Root.studio.trFmt("%1 处铅笔层", "%1 tagged", [mode2Root.studio.controller.rehearsalLayerCount])
                            font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true
                            color: mode2Root.studio.controller.rehearsalLayerCount > 0 ? mode2Root.studio.chipActiveText : mode2Root.studio.okText
                        }
                    }
                }
                Text {
                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                    text: mode2Root.studio.tr("非破坏性管理排练弓指法与力度批注，一键剥离即可导出纯净出版原典版。", "Manage rehearsal annotations non-destructively and strip back to spotless Urtext in one click.")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 12; color: mode2Root.studio.textSecondary
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Rectangle {
                        Layout.fillWidth: true; height: 32; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: inspRehMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("检视排练层", "Inspect"); font.family: mode2Root.studio.uiFont; font.pixelSize: 12; font.bold: true; color: mode2Root.studio.textPrimary }
                        MouseArea { id: inspRehMa; objectName: "inspectRehearsalBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runRehearsalLayerOnCurrent("inspect", "") }
                    }
                    Rectangle {
                        Layout.fillWidth: true; height: 32; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: stripRehMa.containsMouse ? mode2Root.studio.accentHover : mode2Root.studio.accentCol
                        Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("恢复原典版", "Strip to Urtext"); font.family: mode2Root.studio.uiFont; font.pixelSize: 12; font.bold: true; color: "#FFFFFF" }
                        MouseArea { id: stripRehMa; objectName: "stripRehearsalBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runRehearsalLayerOnCurrent("strip", "") }
                    }
                }
                Rectangle {
                    Layout.fillWidth: true; implicitHeight: Math.max(32, tagRehTxt.implicitHeight + 10); radius: 6; clip: true
                    opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                    color: tagRehMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.fieldBg; border.width: 1; border.color: mode2Root.studio.lineCol
                    Text { id: tagRehTxt; anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter; anchors.leftMargin: 8; anchors.rightMargin: 8; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap; text: mode2Root.studio.tr("对照原典标蓝批注…", "Tag Edits vs Urtext…"); font.family: mode2Root.studio.uiFont; font.pixelSize: 12; color: mode2Root.studio.textPrimary }
                    MouseArea {
                        id: tagRehMa; objectName: "tagRehearsalBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            var base = mode2Root.studio.controller.pickLocalFile(mode2Root.studio.tr("选择原典版基准乐谱", "Select Urtext Baseline"), "MusicXML (*.musicxml *.xml *.mxl)")
                            if (base.length > 0) mode2Root.studio.controller.runRehearsalLayerOnCurrent("tag", base)
                        }
                    }
                }
            }
        }

        // Librarian Card 10 (Hero Top of Publishing): Pre-Concert Stage-Readiness Gate, Auto-Prepare & Concert/Transposed Toggle
        Rectangle {
            visible: mode2Root.studio.showLibrarianTab && mode2Root.studio.showPublishingTools && (mode2Root.studio.publishingCategory === "all" || mode2Root.studio.publishingCategory === "audit")
            Layout.fillWidth: true
            implicitHeight: rdyCardIn.implicitHeight + 22
            radius: 8; color: mode2Root.studio.cardBg; border.width: 1; border.color: mode2Root.studio.chipActiveBorder

            ColumnLayout {
                id: rdyCardIn
                anchors.fill: parent; anchors.margins: 12; spacing: 8

                Text {
                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                    text: mode2Root.studio.tr("登台就绪检查 · 整谱准备 · 实音切换", "Stage Readiness · Auto-Prepare · Pitch Mode")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 14; font.bold: true; color: mode2Root.studio.textPrimary
                }
                Text {
                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                    text: mode2Root.studio.tr("从声部顺序、结构一致性、音域、提示音与翻页核查登台就绪度并导出报告；支持整谱自动准备及实音 / 移调总谱无损切换。", "Audits score order, structural sync, ranges, cue notes, and page turns; exports a readiness report and converts between concert and transposed scores.")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.textSecondary
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Rectangle {
                        Layout.fillWidth: true; height: 32; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: autoPrepMa.containsMouse ? mode2Root.studio.accentHover : mode2Root.studio.accentCol
                        Text { anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("整谱登台准备", "Stage Auto-Prepare"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: "#FFFFFF" }
                        MouseArea { id: autoPrepMa; objectName: "autoPrepareStageBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runAutoPrepareStageOnCurrent(mode2Root.studio.scoreOrderPreset, mode2Root.studio.layoutPreset, mode2Root.studio.deskRosterPreset, !mode2Root.studio.controller.preferSaveAsCopy) }
                    }
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Rectangle {
                        Layout.fillWidth: true; height: 30; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: rdyAudMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("登台就绪检查", "Readiness Audit"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.textPrimary }
                        MouseArea { id: rdyAudMa; objectName: "preconcertReadinessBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runPreconcertReadinessOnCurrent(mode2Root.studio.deskRosterPreset, mode2Root.studio.scoreOrderPreset, mode2Root.studio.layoutPreset) }
                    }
                    Rectangle {
                        Layout.fillWidth: true; height: 30; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: rdyPdfMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("导出就绪报告 PDF", "Certificate PDF"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.textPrimary }
                        MouseArea { id: rdyPdfMa; objectName: "exportReadinessPdfBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runExportReadinessPdfOnCurrent(mode2Root.studio.deskRosterPreset, mode2Root.studio.scoreOrderPreset, mode2Root.studio.layoutPreset) }
                    }
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Rectangle {
                        Layout.fillWidth: true; height: 28; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: cPitchMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("实音总谱 (C)", "Concert Pitch"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.textPrimary }
                        MouseArea { id: cPitchMa; objectName: "convertConcertPitchBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runConvertPitchModeOnCurrent("concert", !mode2Root.studio.controller.preferSaveAsCopy, mode2Root.studio.pitchModeKeylessBrass) }
                    }
                    Rectangle {
                        Layout.fillWidth: true; height: 28; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: tPitchMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("移调总谱", "Transposed Score"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.textPrimary }
                        MouseArea { id: tPitchMa; objectName: "convertTransposedPitchBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runConvertPitchModeOnCurrent("transposed", !mode2Root.studio.controller.preferSaveAsCopy, mode2Root.studio.pitchModeKeylessBrass) }
                    }
                }
                Rectangle {
                    Layout.fillWidth: true; height: 24; radius: 5
                    color: mode2Root.studio.pitchModeKeylessBrass ? mode2Root.studio.chipActiveBg : (kbPitchMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg)
                    border.width: 1; border.color: mode2Root.studio.pitchModeKeylessBrass ? mode2Root.studio.chipActiveBorder : mode2Root.studio.lineCol
                    Text {
                        anchors.centerIn: parent; width: parent.width - 12; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight
                        text: (mode2Root.studio.pitchModeKeylessBrass ? "✓ " : "○ ") + (mode2Root.studio.tr("无调号铜管记谱", "Keyless Brass"))
                        font.family: mode2Root.studio.uiFont; font.pixelSize: 10; font.bold: mode2Root.studio.pitchModeKeylessBrass
                        color: mode2Root.studio.pitchModeKeylessBrass ? mode2Root.studio.chipActiveText : mode2Root.studio.textSecondary
                    }
                    MouseArea { id: kbPitchMa; objectName: "pitchKeylessBrassToggle"; anchors.fill: parent; hoverEnabled: true; enabled: !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.pitchModeKeylessBrass = !mode2Root.studio.pitchModeKeylessBrass }
                }
                Rectangle {
                    visible: mode2Root.studio.controller.readinessReport.score !== undefined
                    Layout.fillWidth: true
                    implicitHeight: rdyResTxt.implicitHeight + 12
                    radius: 6
                    color: String(mode2Root.studio.controller.readinessReport.grade || "") === "STAGE_READY" ? mode2Root.studio.okBg : (String(mode2Root.studio.controller.readinessReport.grade || "") === "BLOCKED" ? mode2Root.studio.errBg : mode2Root.studio.warnBg)
                    border.width: 1
                    border.color: String(mode2Root.studio.controller.readinessReport.grade || "") === "STAGE_READY" ? mode2Root.studio.okBorder : (String(mode2Root.studio.controller.readinessReport.grade || "") === "BLOCKED" ? mode2Root.studio.errBorder : mode2Root.studio.warnBorder)
                    Text {
                        id: rdyResTxt
                        anchors.fill: parent; anchors.margins: 6; wrapMode: Text.WordWrap
                        text: mode2Root.studio.zh ? String(mode2Root.studio.controller.readinessReport.summary_zh || "") : String(mode2Root.studio.controller.readinessReport.summary_en || "")
                        font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true
                        color: String(mode2Root.studio.controller.readinessReport.grade || "") === "STAGE_READY" ? mode2Root.studio.okText : (String(mode2Root.studio.controller.readinessReport.grade || "") === "BLOCKED" ? mode2Root.studio.errText : mode2Root.studio.warnText)
                    }
                }
                Rectangle {
                    readonly property int strippableCnt: Number(mode2Root.studio.controller.readinessReport.strippable_omr_uncertain_count || 0)
                    visible: strippableCnt > 0
                    Layout.fillWidth: true; height: 28; radius: 6
                    opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                    color: rdyClrUncMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.warnBorder
                    Text {
                        anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight
                        text: mode2Root.studio.zh
                            ? ("确认并清除 " + parent.strippableCnt + " 处 OMR 存疑标记")
                            : ("Clear " + parent.strippableCnt + " Reviewed OMR Uncertain Marker(s)")
                        font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.warnText
                    }
                    MouseArea {
                        id: rdyClrUncMa; objectName: "readinessStripOmrBtn"; anchors.fill: parent; hoverEnabled: true
                        enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor
                        onClicked: mode2Root.studio.controller.runStripOmrUncertainOnCurrent(!mode2Root.studio.controller.preferSaveAsCopy)
                    }
                }
                Rectangle {
                    readonly property int otherCheckCnt: Number(mode2Root.studio.controller.readinessReport.non_uncertain_omr_checks_count || 0)
                    visible: otherCheckCnt > 0
                    Layout.fillWidth: true; height: 26; radius: 6
                    color: rdyRevOtherMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                    Text {
                        anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight
                        text: mode2Root.studio.zh
                            ? ("仍有 " + parent.otherCheckCnt + " 处 OMR 待核对项（连线/节奏/分歧）→ 打开对照栏复核")
                            : (parent.otherCheckCnt + " other OMR check(s) (slur/rhythm/diff) — open Compare Pane")
                        font.family: mode2Root.studio.uiFont; font.pixelSize: 10; font.bold: true; color: mode2Root.studio.textPrimary
                    }
                    MouseArea {
                        id: rdyRevOtherMa; objectName: "readinessReviewOtherOmrBtn"; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                        onClicked: mode2Root.studio.controller.showOmrCompare = true
                    }
                }
            }
        }

        // Librarian Card 5 (v0.9.0): Woodwind & Brass Condensing (a 2 / 1. / 2.) & Exploding
        Rectangle {
            visible: mode2Root.studio.showLibrarianTab && mode2Root.studio.showPublishingTools && (mode2Root.studio.publishingCategory === "all" || mode2Root.studio.publishingCategory === "layout")
            Layout.fillWidth: true
            implicitHeight: condCardIn.implicitHeight + 22
            radius: 8; color: mode2Root.studio.cardBg; border.width: 1; border.color: mode2Root.studio.lineCol

            ColumnLayout {
                id: condCardIn
                anchors.fill: parent; anchors.margins: 12; spacing: 8

                Text { Layout.fillWidth: true; wrapMode: Text.WordWrap;
                    text: mode2Root.studio.tr("管乐共行并谱 / 拆谱（a 2 · 1. · 2.）", "Condense & Explode Winds (a 2 / 1. / 2.)")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 14; font.bold: true; color: mode2Root.studio.textPrimary
                }
                Text {
                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                    text: mode2Root.studio.tr("将两行木管/铜管并入总谱共行并自动标注 a 2、1.、2. 与双声部符干，或将共行声部拆回两位乐手。", "Condense two wind/brass staves onto one shared staff (a 2 / 1. / 2.), or explode back into 2 independent players.")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 12; color: mode2Root.studio.textSecondary
                }
                RowLayout {
                    visible: mode2Root.studio.controller.partsList.length >= 2 && mode2Root.studio.controller.partsList.length <= 6
                    Layout.fillWidth: true; spacing: 6
                    Text { text: mode2Root.studio.tr("声部 1:", "P1:"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.textSecondary }
                    Flow {
                        Layout.fillWidth: true; spacing: 4
                        Repeater {
                            model: mode2Root.studio.controller.partsList
                            delegate: Rectangle {
                                id: c1Chip
                                required property int index
                                required property var modelData
                                readonly property bool act: mode2Root.studio.condenseIdx1 === index
                                implicitWidth: Math.min(108, c1Lbl.implicitWidth + 10); height: 22; radius: 5
                                color: act ? mode2Root.studio.accentCol : mode2Root.studio.chipBg; border.width: 1; border.color: act ? mode2Root.studio.accentCol : mode2Root.studio.lineCol
                                Text { id: c1Lbl; anchors.centerIn: parent; width: parent.width - 6; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: c1Chip.modelData.name; font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: c1Chip.act; color: c1Chip.act ? "#FFFFFF" : mode2Root.studio.textPrimary }
                                MouseArea { anchors.fill: parent; enabled: !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.condenseIdx1 = c1Chip.index }
                            }
                        }
                    }
                }
                RowLayout {
                    visible: mode2Root.studio.controller.partsList.length >= 2 && mode2Root.studio.controller.partsList.length <= 6
                    Layout.fillWidth: true; spacing: 6
                    Text { text: mode2Root.studio.tr("声部 2:", "P2:"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.textSecondary }
                    Flow {
                        Layout.fillWidth: true; spacing: 4
                        Repeater {
                            model: mode2Root.studio.controller.partsList
                            delegate: Rectangle {
                                id: c2Chip
                                required property int index
                                required property var modelData
                                visible: index !== mode2Root.studio.condenseIdx1
                                readonly property bool act: mode2Root.studio.condenseIdx2 === index
                                implicitWidth: Math.min(108, c2Lbl.implicitWidth + 10); height: 22; radius: 5
                                color: act ? mode2Root.studio.chipActiveBg : mode2Root.studio.chipBg; border.width: 1; border.color: act ? mode2Root.studio.chipActiveBorder : mode2Root.studio.lineCol
                                Text { id: c2Lbl; anchors.centerIn: parent; width: parent.width - 6; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: c2Chip.modelData.name; font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: c2Chip.act; color: c2Chip.act ? mode2Root.studio.chipActiveText : mode2Root.studio.textPrimary }
                                MouseArea { anchors.fill: parent; enabled: !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.condenseIdx2 = c2Chip.index }
                            }
                        }
                    }
                }
                RowLayout {
                    visible: mode2Root.studio.controller.partsList.length > 6
                    Layout.fillWidth: true; spacing: 6
                    Text { text: mode2Root.studio.tr("声部 1:", "P1:"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.textSecondary }
                    GracefulMelodyStudioPartCombo {
            studio: mode2Root.studio
                        objectName: "partCombo_cond1"
                        Accessible.name: mode2Root.studio.tr("管乐并谱声部 1", "Wind condense part 1")
                        model: mode2Root.studio.allPartComboLabels("")
                        targetIndex: Math.max(0, mode2Root.studio.condenseIdx1)
                        onActivated: function(idx) {
                            mode2Root.studio.condenseIdx1 = idx
                            if (mode2Root.studio.condenseIdx2 === idx && mode2Root.studio.controller.partsList.length > 1) {
                                mode2Root.studio.condenseIdx2 = (idx + 1) % mode2Root.studio.controller.partsList.length
                            }
                        }
                    }
                }
                RowLayout {
                    visible: mode2Root.studio.controller.partsList.length > 6
                    Layout.fillWidth: true; spacing: 6
                    Text { text: mode2Root.studio.tr("声部 2:", "P2:"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.textSecondary }
                    GracefulMelodyStudioPartCombo {
            studio: mode2Root.studio
                        objectName: "partCombo_cond2"
                        Accessible.name: mode2Root.studio.tr("管乐并谱声部 2", "Wind condense part 2")
                        model: mode2Root.studio.allPartComboLabels("")
                        targetIndex: Math.max(0, mode2Root.studio.condenseIdx2)
                        onActivated: function(idx) {
                            if (idx === mode2Root.studio.condenseIdx1 && mode2Root.studio.controller.partsList.length > 1) {
                                mode2Root.studio.condenseIdx1 = mode2Root.studio.condenseIdx2
                            }
                            mode2Root.studio.condenseIdx2 = idx
                        }
                    }
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Rectangle {
                        Layout.fillWidth: true; height: 32; radius: 6
                        readonly property bool ready: mode2Root.studio.controller.hasScore && mode2Root.studio.controller.partsList.length >= 2 && mode2Root.studio.condenseIdx1 !== mode2Root.studio.condenseIdx2 && !mode2Root.studio.controller.sidecarBusy
                        opacity: ready ? 1.0 : 0.45
                        color: condGoMa.containsMouse ? mode2Root.studio.accentHover : mode2Root.studio.accentCol
                        Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("共行并谱 (a 2)", "Condense (a 2)"); font.family: mode2Root.studio.uiFont; font.pixelSize: 12; font.bold: true; color: "#FFFFFF" }
                        MouseArea {
                            id: condGoMa; objectName: "condenseWindsBtn"; anchors.fill: parent; hoverEnabled: true
                            enabled: mode2Root.studio.controller.hasScore && mode2Root.studio.controller.partsList.length >= 2 && mode2Root.studio.condenseIdx1 !== mode2Root.studio.condenseIdx2 && !mode2Root.studio.controller.sidecarBusy
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                var p1 = mode2Root.studio.controller.partsList[mode2Root.studio.condenseIdx1]
                                var p2 = mode2Root.studio.controller.partsList[mode2Root.studio.condenseIdx2]
                                if (p1 && p2) {
                                    mode2Root.studio.controller.runCondenseWindsOnCurrent(String(p1.partId || "P1"), String(p2.partId || "P2"), "", !mode2Root.studio.controller.preferSaveAsCopy)
                                }
                            }
                        }
                    }
                    Rectangle {
                        Layout.fillWidth: true; height: 32; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && mode2Root.studio.controller.partsList.length >= 1 && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: explGoMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("拆分共行声部", "Explode to 2"); font.family: mode2Root.studio.uiFont; font.pixelSize: 12; font.bold: true; color: mode2Root.studio.textPrimary }
                        MouseArea {
                            id: explGoMa; objectName: "explodeWindsBtn"; anchors.fill: parent; hoverEnabled: true
                            enabled: mode2Root.studio.controller.hasScore && mode2Root.studio.controller.partsList.length >= 1 && !mode2Root.studio.controller.sidecarBusy
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                var p1 = mode2Root.studio.controller.partsList[mode2Root.studio.condenseIdx1]
                                mode2Root.studio.controller.runExplodeWindsOnCurrent(String((p1 && p1.partId) ? p1.partId : "P1"), "", "", !mode2Root.studio.controller.preferSaveAsCopy)
                            }
                        }
                    }
                }
            }
        }

        // Librarian Card 6 (v0.9.0): Transposing-Instrument Substitution
        Rectangle {
            visible: mode2Root.studio.showLibrarianTab && mode2Root.studio.showPublishingTools && (mode2Root.studio.publishingCategory === "all" || mode2Root.studio.publishingCategory === "layout")
            Layout.fillWidth: true
            implicitHeight: subCardIn.implicitHeight + 22
            radius: 8; color: mode2Root.studio.cardBg; border.width: 1; border.color: mode2Root.studio.lineCol

            ColumnLayout {
                id: subCardIn
                anchors.fill: parent; anchors.margins: 12; spacing: 8

                Text {
                    text: mode2Root.studio.tr("移调乐器代吹转换", "Instrument Substitution")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 14; font.bold: true; color: mode2Root.studio.textPrimary
                }
                Text {
                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                    text: mode2Root.studio.tr("保持实音不变，自动重写记谱音高、等音调号与移调标记（如 A 调单簧管 ↔ B♭ 单簧管、E♭ 圆号 ↔ F 圆号）。", "Preserves exact sounding pitch while rewriting written notes, key signature, and transposition.")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 12; color: mode2Root.studio.textSecondary
                }
                Flow {
                    visible: mode2Root.studio.controller.partsList.length > 1 && mode2Root.studio.controller.partsList.length <= 6
                    Layout.fillWidth: true; spacing: 4
                    Repeater {
                        model: mode2Root.studio.controller.partsList
                        delegate: Rectangle {
                            id: spSubChip
                            required property int index
                            required property var modelData
                            readonly property bool act: mode2Root.studio.subPartIndex === index
                            implicitWidth: Math.min(110, spSubLbl.implicitWidth + 10); height: 22; radius: 5
                            color: act ? mode2Root.studio.accentCol : mode2Root.studio.chipBg; border.width: 1; border.color: act ? mode2Root.studio.accentCol : mode2Root.studio.lineCol
                            Text { id: spSubLbl; anchors.centerIn: parent; width: parent.width - 6; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: spSubChip.modelData.name; font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: spSubChip.act; color: spSubChip.act ? "#FFFFFF" : mode2Root.studio.textPrimary }
                            MouseArea { anchors.fill: parent; enabled: !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.subPartIndex = spSubChip.index }
                        }
                    }
                }
                GracefulMelodyStudioPartCombo {
            studio: mode2Root.studio
                    objectName: "partCombo_sub"
                    visible: mode2Root.studio.controller.partsList.length > 6
                    Accessible.name: mode2Root.studio.tr("选择代吹转换声部", "Select part for instrument substitution")
                    model: mode2Root.studio.allPartComboLabels("")
                    targetIndex: Math.max(0, mode2Root.studio.subPartIndex)
                    onActivated: function(idx) { mode2Root.studio.subPartIndex = idx }
                }
                Flow {
                    Layout.fillWidth: true; spacing: 5
                    Repeater {
                        model: mode2Root.studio.showHistoricalCrooks ? [
                            { k: "clarinet_a", zh: "A调单簧管", en: "Cl. in A" },
                            { k: "clarinet_bb", zh: "B♭单簧管", en: "Cl. in Bb" },
                            { k: "clarinet_c", zh: "C调单簧管", en: "Cl. in C" },
                            { k: "clarinet_eb", zh: "E♭小单簧管", en: "Cl. in Eb" },
                            { k: "bass_clarinet_bb", zh: "B♭低音单簧管", en: "Bass Cl. Bb" },
                            { k: "horn_f", zh: "F调圆号", en: "Hn. in F" },
                            { k: "horn_eb", zh: "E♭圆号", en: "Hn. in Eb" },
                            { k: "horn_e", zh: "E调圆号", en: "Hn. in E" },
                            { k: "horn_d", zh: "D调圆号", en: "Hn. in D" },
                            { k: "horn_g", zh: "G调圆号", en: "Hn. in G" },
                            { k: "horn_bb_alto", zh: "高音B♭圆号", en: "Hn. Bb Alto" },
                            { k: "horn_bb_basso", zh: "低音B♭圆号", en: "Hn. Bb Basso" },
                            { k: "horn_c", zh: "C调圆号", en: "Hn. in C" },
                            { k: "trumpet_c", zh: "C调小号", en: "Tpt. in C" },
                            { k: "trumpet_bb", zh: "B♭小号", en: "Tpt. in Bb" },
                            { k: "trumpet_d", zh: "D调小号", en: "Tpt. in D" },
                            { k: "trumpet_eb", zh: "E♭小号", en: "Tpt. in Eb" },
                            { k: "trumpet_e", zh: "E调小号", en: "Tpt. in E" },
                            { k: "trumpet_f", zh: "F调小号", en: "Tpt. in F" },
                            { k: "trumpet_a", zh: "A调小号", en: "Tpt. in A" },
                            { k: "cor_anglais", zh: "英国管(F)", en: "Cor Anglais" },
                            { k: "oboe", zh: "双簧管(C)", en: "Oboe (C)" }
                        ] : [
                            { k: "clarinet_a", zh: "A调单簧管", en: "Cl. in A" },
                            { k: "clarinet_bb", zh: "B♭单簧管", en: "Cl. in Bb" },
                            { k: "horn_f", zh: "F调圆号", en: "Hn. in F" },
                            { k: "horn_eb", zh: "E♭圆号", en: "Hn. in Eb" },
                            { k: "trumpet_c", zh: "C调小号", en: "Tpt. in C" },
                            { k: "trumpet_bb", zh: "B♭小号", en: "Tpt. in Bb" },
                            { k: "cor_anglais", zh: "英国管(F)", en: "Cor Anglais" },
                            { k: "oboe", zh: "双簧管(C)", en: "Oboe (C)" }
                        ]
                        delegate: Rectangle {
                            id: instChip
                            required property var modelData
                            readonly property bool act: mode2Root.studio.subTargetInst === modelData.k
                            implicitWidth: instLbl.implicitWidth + 12; height: 24; radius: 5
                            color: act ? mode2Root.studio.chipActiveBg : (instMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg)
                            border.width: 1; border.color: act ? mode2Root.studio.chipActiveBorder : mode2Root.studio.lineCol
                            Text { id: instLbl; anchors.centerIn: parent; text: mode2Root.studio.tr(instChip.modelData.zh, instChip.modelData.en); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: instChip.act; color: instChip.act ? mode2Root.studio.chipActiveText : mode2Root.studio.textPrimary }
                            MouseArea { id: instMa; objectName: "subInstChip_" + instChip.modelData.k; anchors.fill: parent; enabled: !mode2Root.studio.controller.sidecarBusy; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.subTargetInst = instChip.modelData.k }
                        }
                    }
                }
                Text {
                    objectName: "subTargetSummaryLabel"
                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                    text: (mode2Root.studio.tr("当前目标乐器：", "Selected target: ")) + mode2Root.crookDisplayName(mode2Root.studio.subTargetInst) + " (" + mode2Root.studio.subTargetInst + ")"
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 10; font.bold: true; color: mode2Root.studio.chipActiveText
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Rectangle {
                        Layout.fillWidth: true; height: 24; radius: 5
                        color: mode2Root.studio.showHistoricalCrooks ? mode2Root.studio.chipActiveBg : (crookMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg)
                        border.width: 1; border.color: mode2Root.studio.showHistoricalCrooks ? mode2Root.studio.chipActiveBorder : mode2Root.studio.lineCol
                        Text {
                            anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight
                            text: mode2Root.studio.showHistoricalCrooks
                                ? (mode2Root.studio.tr("收起变音管", "Hide Crooks"))
                                : (mode2Root.studio.tr("古典变音管 (22 调)", "Historical Crooks (22)"))
                            font.family: mode2Root.studio.uiFont; font.pixelSize: 10; font.bold: mode2Root.studio.showHistoricalCrooks
                            color: mode2Root.studio.showHistoricalCrooks ? mode2Root.studio.chipActiveText : mode2Root.studio.textSecondary
                        }
                        MouseArea { id: crookMa; objectName: "toggleHistoricalCrooksBtn"; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.showHistoricalCrooks = !mode2Root.studio.showHistoricalCrooks }
                    }
                    Rectangle {
                        readonly property bool brassTarget: mode2Root.isBrassCrook(mode2Root.studio.subTargetInst)
                        readonly property bool activeKl: brassTarget && mode2Root.studio.subPreserveKeylessBrass
                        Layout.fillWidth: true; height: 24; radius: 5
                        opacity: brassTarget ? 1.0 : 0.45
                        color: activeKl ? mode2Root.studio.chipActiveBg : (subKbMa.containsMouse && brassTarget ? mode2Root.studio.chipHover : mode2Root.studio.chipBg)
                        border.width: 1; border.color: activeKl ? mode2Root.studio.chipActiveBorder : mode2Root.studio.lineCol
                        Text {
                            anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight
                            text: (parent.activeKl ? "✓ " : "○ ") + (mode2Root.studio.tr("无调号铜管记谱", "Keyless Brass"))
                            font.family: mode2Root.studio.uiFont; font.pixelSize: 10; font.bold: parent.activeKl
                            color: parent.activeKl ? mode2Root.studio.chipActiveText : mode2Root.studio.textSecondary
                        }
                        MouseArea { id: subKbMa; objectName: "subKeylessBrassToggle"; anchors.fill: parent; hoverEnabled: true; enabled: parent.brassTarget && !mode2Root.studio.controller.sidecarBusy; cursorShape: parent.brassTarget ? Qt.PointingHandCursor : Qt.ArrowCursor; onClicked: mode2Root.studio.subPreserveKeylessBrass = !mode2Root.studio.subPreserveKeylessBrass }
                    }
                }
                Rectangle {
                    Layout.fillWidth: true; height: 32; radius: 6
                    opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                    color: subGoMa.containsMouse ? mode2Root.studio.accentHover : mode2Root.studio.accentCol
                    Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("实音不变代吹转换", "Substitute Instrument"); font.family: mode2Root.studio.uiFont; font.pixelSize: 12; font.bold: true; color: "#FFFFFF" }
                    MouseArea {
                        id: subGoMa; objectName: "substituteInstBtn"; anchors.fill: parent; hoverEnabled: true
                        enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            var p = mode2Root.studio.controller.partsList[mode2Root.studio.subPartIndex]
                            var effKl = mode2Root.isBrassCrook(mode2Root.studio.subTargetInst) && mode2Root.studio.subPreserveKeylessBrass
                            mode2Root.studio.controller.runSubstituteInstrumentOnCurrent(String((p && p.partId) ? p.partId : "P1"), mode2Root.studio.subTargetInst, !mode2Root.studio.controller.preferSaveAsCopy, effKl)
                        }
                    }
                }
            }
        }

        // Librarian Card 7 (v0.9.1): Concert Paper Layout, Smart Page Turns & Duplex Booklet PDF
        Rectangle {
            visible: mode2Root.studio.showLibrarianTab && mode2Root.studio.showPublishingTools && (mode2Root.studio.publishingCategory === "all" || mode2Root.studio.publishingCategory === "layout")
            Layout.fillWidth: true
            implicitHeight: layCardIn.implicitHeight + 22
            radius: 8; color: mode2Root.studio.cardBg; border.width: 1; border.color: mode2Root.studio.lineCol

            ColumnLayout {
                id: layCardIn
                anchors.fill: parent; anchors.margins: 12; spacing: 8

                Text { Layout.fillWidth: true; wrapMode: Text.WordWrap;
                    text: mode2Root.studio.tr("智能翻页 · 乐团大开本排页 & 骑马钉", "Smart Page Turns · Concert Layout & Booklet")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 14; font.bold: true; color: mode2Root.studio.textPrimary
                }
                Text {
                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                    text: mode2Root.studio.tr("自动将奇数（右手）页翻页对齐至多小节休止符或空拍处，无空拍时自动标注 V.S.，并支持双面骑马钉拼版送印。", "Aligns odd (recto) page turns to multi-bar rests/trailing rests, adds V.S. when active, and imposes duplex booklets.")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.textSecondary
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 5
                    Repeater {
                        model: [
                            { k: "a4", zh: "A4", en: "A4" },
                            { k: "b4", zh: "B4 推荐", en: "B4 Std" },
                            { k: "concert_9x12", zh: "9×12\"", en: "9×12\"" },
                            { k: "symphony_10x13", zh: "10×13\"", en: "10×13\"" }
                        ]
                        delegate: Rectangle {
                            id: ppChip
                            required property var modelData
                            readonly property bool act: mode2Root.studio.layoutPreset === modelData.k
                            Layout.fillWidth: true; height: 26; radius: 5
                            color: act ? mode2Root.studio.chipActiveBg : (ppMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg)
                            border.width: 1; border.color: act ? mode2Root.studio.chipActiveBorder : mode2Root.studio.lineCol
                            Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr(ppChip.modelData.zh, ppChip.modelData.en); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: ppChip.act; color: ppChip.act ? mode2Root.studio.chipActiveText : mode2Root.studio.textPrimary }
                            MouseArea { id: ppMa; anchors.fill: parent; enabled: !mode2Root.studio.controller.sidecarBusy; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.layoutPreset = ppChip.modelData.k }
                        }
                    }
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 5
                    Rectangle {
                        Layout.fillWidth: true; Layout.fillHeight: true; implicitHeight: Math.max(26, ptRecTxt.implicitHeight + 8); radius: 5; clip: true
                        readonly property bool act: !mode2Root.studio.pageTurnStartOnVerso
                        color: act ? mode2Root.studio.chipActiveBg : (ptRecMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg)
                        border.width: 1; border.color: act ? mode2Root.studio.chipActiveBorder : mode2Root.studio.lineCol
                        Text { id: ptRecTxt; anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter; anchors.leftMargin: 6; anchors.rightMargin: 6; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap; text: mode2Root.studio.tr("右页起谱 (p.1)", "Recto Start (p.1)"); font.family: mode2Root.studio.uiFont; font.pixelSize: 10; font.bold: parent.act; color: parent.act ? mode2Root.studio.chipActiveText : mode2Root.studio.textSecondary }
                        MouseArea { id: ptRecMa; objectName: "pageTurnRectoChip"; anchors.fill: parent; hoverEnabled: true; enabled: !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.pageTurnStartOnVerso = false }
                    }
                    Rectangle {
                        Layout.fillWidth: true; Layout.fillHeight: true; implicitHeight: Math.max(26, ptVerTxt.implicitHeight + 8); radius: 5; clip: true
                        readonly property bool act: mode2Root.studio.pageTurnStartOnVerso
                        color: act ? mode2Root.studio.chipActiveBg : (ptVerMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg)
                        border.width: 1; border.color: act ? mode2Root.studio.chipActiveBorder : mode2Root.studio.lineCol
                        Text { id: ptVerTxt; anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter; anchors.leftMargin: 6; anchors.rightMargin: 6; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap; text: mode2Root.studio.tr("左页起谱 (p.2)", "Verso Start (p.2)"); font.family: mode2Root.studio.uiFont; font.pixelSize: 10; font.bold: parent.act; color: parent.act ? mode2Root.studio.chipActiveText : mode2Root.studio.textSecondary }
                        MouseArea { id: ptVerMa; objectName: "pageTurnVersoChip"; anchors.fill: parent; hoverEnabled: true; enabled: !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.pageTurnStartOnVerso = true }
                    }
                }
                Rectangle {
                    Layout.fillWidth: true; implicitHeight: Math.max(32, ptGoTxt.implicitHeight + 10); radius: 6; clip: true
                    opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                    color: ptGoMa.containsMouse ? mode2Root.studio.chipActiveBg : mode2Root.studio.fieldBg
                    border.width: 1; border.color: mode2Root.studio.chipActiveBorder
                    Text { id: ptGoTxt; anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter; anchors.leftMargin: 8; anchors.rightMargin: 8; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap; text: mode2Root.studio.tr("智能翻页优化", "Optimize Page Turns"); font.family: mode2Root.studio.uiFont; font.pixelSize: 12; font.bold: true; color: mode2Root.studio.chipActiveText }
                    MouseArea { id: ptGoMa; objectName: "optimizePageTurnsBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runOptimizePageTurnsOnCurrent(mode2Root.studio.layoutPreset, 0, true, !mode2Root.studio.controller.preferSaveAsCopy, mode2Root.studio.pageTurnStartOnVerso ? 2 : 1) }
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Rectangle {
                        Layout.fillWidth: true; height: 32; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: layGoMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("应用乐团排页", "Apply Layout"); font.family: mode2Root.studio.uiFont; font.pixelSize: 12; font.bold: true; color: mode2Root.studio.textPrimary }
                        MouseArea { id: layGoMa; objectName: "applyConcertLayoutBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runConcertLayoutOnCurrent(mode2Root.studio.layoutPreset, true, !mode2Root.studio.controller.preferSaveAsCopy, mode2Root.studio.pageTurnStartOnVerso ? 2 : 1) }
                    }
                    Rectangle {
                        Layout.fillWidth: true; height: 32; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: bkGoMa.containsMouse ? mode2Root.studio.accentHover : mode2Root.studio.accentCol
                        Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("导出骑马钉 PDF", "Booklet PDF"); font.family: mode2Root.studio.uiFont; font.pixelSize: 12; font.bold: true; color: "#FFFFFF" }
                        MouseArea { id: bkGoMa; objectName: "exportBookletPdfBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runExportBookletPdfOnCurrent(mode2Root.studio.layoutPreset, true) }
                    }
                }
            }
        }

        // Librarian Card 7B (v0.9.2): String Divisi Split/Condense & Smart Auto-Ledger Clef
        Rectangle {
            visible: mode2Root.studio.showLibrarianTab && mode2Root.studio.showPublishingTools && (mode2Root.studio.publishingCategory === "all" || mode2Root.studio.publishingCategory === "layout")
            Layout.fillWidth: true
            implicitHeight: divClefCardIn.implicitHeight + 22
            radius: 8; color: mode2Root.studio.cardBg; border.width: 1; border.color: mode2Root.studio.lineCol

            ColumnLayout {
                id: divClefCardIn
                anchors.fill: parent; anchors.margins: 12; spacing: 8

                Text { Layout.fillWidth: true; wrapMode: Text.WordWrap;
                    text: mode2Root.studio.tr("弦乐 Divisi 分台与智能换谱号", "String Divisi & Smart Auto-Ledger Clef")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 14; font.bold: true; color: mode2Root.studio.textPrimary
                }
                Text {
                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                    text: mode2Root.studio.tr("将弦乐和弦或双声部拆分为外席/内席分台（div. 1/2），或为中提琴、大提琴、大管、长号自动优化高把位谱号以减少加线。", "Split string chords/voices into outside/inside desk parts (div. 1/2), or auto-switch Viola/Cello/Bassoon/Trombone clefs to eliminate excess ledger lines.")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.textSecondary
                }
                Flow {
                    visible: mode2Root.studio.controller.partsList.length <= 6
                    Layout.fillWidth: true; spacing: 5
                    Repeater {
                        model: mode2Root.studio.controller.partsList
                        delegate: Rectangle {
                            id: dvPartChip
                            required property int index
                            required property var modelData
                            readonly property bool act: mode2Root.studio.divisiPartIndex === index
                            implicitWidth: Math.min(126, dvPartLbl.implicitWidth + 12); height: 24; radius: 5
                            color: act ? mode2Root.studio.chipActiveBg : (dvPartMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg)
                            border.width: 1; border.color: act ? mode2Root.studio.chipActiveBorder : mode2Root.studio.lineCol
                            Text {
                                id: dvPartLbl
                                anchors.verticalCenter: parent.verticalCenter
                                anchors.horizontalCenter: parent.horizontalCenter
                                width: Math.min(implicitWidth, parent.width - 8)
                                elide: Text.ElideRight
                                text: String(dvPartChip.modelData.name || ("P" + (dvPartChip.index + 1)))
                                font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: dvPartChip.act
                                color: dvPartChip.act ? mode2Root.studio.chipActiveText : mode2Root.studio.textPrimary
                            }
                            MouseArea { id: dvPartMa; anchors.fill: parent; enabled: !mode2Root.studio.controller.sidecarBusy; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.divisiPartIndex = dvPartChip.index }
                        }
                    }
                }
                GracefulMelodyStudioPartCombo {
            studio: mode2Root.studio
                    objectName: "partCombo_divisi"
                    visible: mode2Root.studio.controller.partsList.length > 6
                    Accessible.name: mode2Root.studio.tr("选择分台或换谱号声部", "Select part for divisi or clef optimization")
                    model: mode2Root.studio.allPartComboLabels("")
                    targetIndex: Math.max(0, mode2Root.studio.divisiPartIndex)
                    onActivated: function(idx) { mode2Root.studio.divisiPartIndex = idx }
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Rectangle {
                        Layout.fillWidth: true; Layout.fillHeight: true; implicitHeight: Math.max(30, dvSpTxt.implicitHeight + 10); radius: 6; clip: true
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy && mode2Root.studio.controller.partsList.length > 0 ? 1.0 : 0.45
                        color: dvSpMa.containsMouse ? mode2Root.studio.chipActiveBg : mode2Root.studio.fieldBg; border.width: 1; border.color: mode2Root.studio.chipActiveBorder
                        Text { id: dvSpTxt; anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter; anchors.leftMargin: 6; anchors.rightMargin: 6; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap; text: mode2Root.studio.tr("拆分外席/内席 (div. 1/2)", "Split Divisi (1/2)"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.chipActiveText }
                        MouseArea {
                            id: dvSpMa; objectName: "splitStringDivisiBtn"; anchors.fill: parent; hoverEnabled: true
                            enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy && mode2Root.studio.controller.partsList.length > 0
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                const idx = Math.max(0, Math.min(mode2Root.studio.divisiPartIndex, mode2Root.studio.controller.partsList.length - 1))
                                const pid = String(mode2Root.studio.controller.partsList[idx].partId || ("P" + (idx + 1)))
                                mode2Root.studio.controller.runSplitStringDivisiOnCurrent(pid, 0, 0, !mode2Root.studio.controller.preferSaveAsCopy)
                            }
                        }
                    }
                    Rectangle {
                        id: dvCdBtn
                        Layout.fillWidth: true; Layout.fillHeight: true; implicitHeight: Math.max(30, dvCdTxt.implicitHeight + 10); radius: 6; clip: true
                        readonly property bool canCondensePair: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy && mode2Root.studio.controller.partsList.length >= 2 && mode2Root.studio.divisiPartIndex >= 0 && mode2Root.studio.divisiPartIndex < mode2Root.studio.controller.partsList.length - 1
                        opacity: canCondensePair ? 1.0 : 0.45
                        color: dvCdMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { id: dvCdTxt; anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter; anchors.leftMargin: 6; anchors.rightMargin: 6; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap; text: mode2Root.studio.tr("相邻两台合回声部", "Condense Adjacent"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.textPrimary }
                        MouseArea {
                            id: dvCdMa; objectName: "condenseStringDivisiBtn"; anchors.fill: parent; hoverEnabled: true
                            enabled: dvCdBtn.canCondensePair
                            cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                            onClicked: {
                                const idx = mode2Root.studio.divisiPartIndex
                                if (idx < 0 || idx >= mode2Root.studio.controller.partsList.length - 1) return
                                const pid1 = String(mode2Root.studio.controller.partsList[idx].partId || ("P" + (idx + 1)))
                                const pid2 = String(mode2Root.studio.controller.partsList[idx + 1].partId || ("P" + (idx + 2)))
                                mode2Root.studio.controller.runCondenseStringDivisiOnCurrent(pid1, pid2, "", !mode2Root.studio.controller.preferSaveAsCopy)
                            }
                        }
                    }
                }
                Text {
                    visible: mode2Root.studio.controller.partsList.length >= 2
                    Layout.fillWidth: true; elide: Text.ElideRight
                    text: (mode2Root.studio.divisiPartIndex >= 0 && mode2Root.studio.divisiPartIndex < mode2Root.studio.controller.partsList.length - 1)
                          ? ((mode2Root.studio.tr("合回目标：", "Condense pair: "))
                             + String(mode2Root.studio.controller.partsList[mode2Root.studio.divisiPartIndex].name || ("P" + (mode2Root.studio.divisiPartIndex + 1)))
                             + " + "
                             + String(mode2Root.studio.controller.partsList[mode2Root.studio.divisiPartIndex + 1].name || ("P" + (mode2Root.studio.divisiPartIndex + 2))))
                          : (mode2Root.studio.tr("提示：请选择外席（前一声部）以与相邻内席合回", "Tip: Select upper desk part to condense with next part"))
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 10; color: mode2Root.studio.textSecondary
                }
                Flow {
                    Layout.fillWidth: true; spacing: 5
                    Repeater {
                        model: [
                            { k: "auto_ledger", zh: "自动去加线(推荐)", en: "Auto-Ledger" },
                            { k: "treble", zh: "高音谱号", en: "Treble" },
                            { k: "alto", zh: "中音谱号", en: "Alto" },
                            { k: "tenor", zh: "次中音谱号", en: "Tenor" },
                            { k: "bass", zh: "低音谱号", en: "Bass" }
                        ]
                        delegate: Rectangle {
                            id: clChip
                            required property var modelData
                            readonly property bool act: mode2Root.studio.clefTarget === modelData.k
                            implicitWidth: clLbl.implicitWidth + 10; height: 24; radius: 5
                            color: act ? mode2Root.studio.chipActiveBg : (clMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg)
                            border.width: 1; border.color: act ? mode2Root.studio.chipActiveBorder : mode2Root.studio.lineCol
                            Text { id: clLbl; anchors.centerIn: parent; text: mode2Root.studio.tr(clChip.modelData.zh, clChip.modelData.en); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: clChip.act; color: clChip.act ? mode2Root.studio.chipActiveText : mode2Root.studio.textPrimary }
                            MouseArea { id: clMa; anchors.fill: parent; enabled: !mode2Root.studio.controller.sidecarBusy; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.clefTarget = clChip.modelData.k }
                        }
                    }
                }
                Rectangle {
                    Layout.fillWidth: true; implicitHeight: Math.max(30, clGoTxt.implicitHeight + 10); radius: 6; clip: true
                    opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy && mode2Root.studio.controller.partsList.length > 0 ? 1.0 : 0.45
                    color: clGoMa.containsMouse ? mode2Root.studio.accentHover : mode2Root.studio.accentCol
                    Text { id: clGoTxt; anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter; anchors.leftMargin: 8; anchors.rightMargin: 8; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap; text: mode2Root.studio.tr("应用谱号优化", "Optimize Part Clefs"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: "#FFFFFF" }
                    MouseArea {
                        id: clGoMa; objectName: "convertPartClefBtn"; anchors.fill: parent; hoverEnabled: true
                        enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy && mode2Root.studio.controller.partsList.length > 0
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            const idx = Math.min(mode2Root.studio.divisiPartIndex, mode2Root.studio.controller.partsList.length - 1)
                            const pid = String(mode2Root.studio.controller.partsList[idx].partId || ("P" + (idx + 1)))
                            mode2Root.studio.controller.runConvertPartClefOnCurrent(pid, mode2Root.studio.clefTarget, 1, 0, !mode2Root.studio.controller.preferSaveAsCopy)
                        }
                    }
                }
            }
        }

        // Librarian Card 7C (v0.9.2): Orchestra Stage-Ready Desk Distribution Print Kit
        Rectangle {
            visible: mode2Root.studio.showLibrarianTab && mode2Root.studio.showPublishingTools && (mode2Root.studio.publishingCategory === "all" || mode2Root.studio.publishingCategory === "archive")
            Layout.fillWidth: true
            implicitHeight: deskKitCardIn.implicitHeight + 22
            radius: 8; color: mode2Root.studio.cardBg; border.width: 1; border.color: mode2Root.studio.lineCol

            ColumnLayout {
                id: deskKitCardIn
                anchors.fill: parent; anchors.margins: 12; spacing: 8

                Text {
                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                    text: mode2Root.studio.tr("登台谱台分发包", "Stage Desk Print Kit")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 14; font.bold: true; color: mode2Root.studio.textPrimary
                }
                Text {
                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                    text: mode2Root.studio.tr("按乐团弦乐编制批量生成带首席与台号标注的分谱 PDF（如 Violin I · Desk 1/8），附总目录、排练号索引与印制清单。", "Generates a print-shop ZIP with cover, desk roster TOC, rehearsal index, and desk-stamped part PDFs (Violin I · Desk 1/8 Concertmaster, etc.).")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.textSecondary
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 5
                    Repeater {
                        model: [
                            { k: "romantic_16_14_12_10_8", zh: "16-14-12-10-8 大编", en: "16-14-12-10-8" },
                            { k: "classical_12_10_8_8_6", zh: "12-10-8-8-6 常规", en: "12-10-8-8-6" },
                            { k: "chamber_single", zh: "室内乐 1 份", en: "Chamber (1x)" }
                        ]
                        delegate: Rectangle {
                            id: dkChip
                            required property var modelData
                            readonly property bool act: mode2Root.studio.deskRosterPreset === modelData.k
                            Layout.fillWidth: true; height: 26; radius: 5
                            color: act ? mode2Root.studio.chipActiveBg : (dkMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg)
                            border.width: 1; border.color: act ? mode2Root.studio.chipActiveBorder : mode2Root.studio.lineCol
                            Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr(dkChip.modelData.zh, dkChip.modelData.en); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: dkChip.act; color: dkChip.act ? mode2Root.studio.chipActiveText : mode2Root.studio.textPrimary }
                            MouseArea { id: dkMa; anchors.fill: parent; enabled: !mode2Root.studio.controller.sidecarBusy; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.deskRosterPreset = dkChip.modelData.k }
                        }
                    }
                }
                Rectangle {
                    Layout.fillWidth: true; implicitHeight: Math.max(32, dkGoTxt.implicitHeight + 10); radius: 6; clip: true
                    opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                    color: dkGoMa.containsMouse ? mode2Root.studio.accentHover : mode2Root.studio.accentCol
                    Text { id: dkGoTxt; anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter; anchors.leftMargin: 8; anchors.rightMargin: 8; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap; text: mode2Root.studio.tr("导出谱台包 (ZIP)", "Export Desk Kit"); font.family: mode2Root.studio.uiFont; font.pixelSize: 12; font.bold: true; color: "#FFFFFF" }
                    MouseArea { id: dkGoMa; objectName: "exportStageDeskKitBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runExportStageDeskKitOnCurrent(mode2Root.studio.deskRosterPreset, mode2Root.studio.layoutPreset) }
                }
            }
        }

        // Librarian Card 9 (v0.9.3): Score Order Standardizer, Conductor Piano Reduction & Daniels Instrumentation Sheet
        Rectangle {
            visible: mode2Root.studio.showLibrarianTab && mode2Root.studio.showPublishingTools && (mode2Root.studio.publishingCategory === "all" || mode2Root.studio.publishingCategory === "layout")
            Layout.fillWidth: true
            implicitHeight: archCardIn.implicitHeight + 22
            radius: 8; color: mode2Root.studio.cardBg; border.width: 1; border.color: mode2Root.studio.lineCol

            ColumnLayout {
                id: archCardIn
                anchors.fill: parent; anchors.margins: 12; spacing: 8

                Text {
                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                    text: mode2Root.studio.tr("总谱编制标准 · 指挥钢琴缩谱 · 音域核查", "Score Order · Conductor Piano Reduction · Instrumentation")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 14; font.bold: true; color: mode2Root.studio.textPrimary
                }
                Text {
                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                    text: mode2Root.studio.tr("按国际交响总谱顺序重排声部并加配组括号；合成实音双行指挥/排练钢琴缩谱；生成标准编制简记、音域核查与预估时长单。", "Standardize orchestral score order with section brackets, synthesize a concert-pitch 2-staff piano reduction, and audit instrumentation, ranges, and timing.")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.textSecondary
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Repeater {
                        model: [
                            { k: "philharmonic_full", zh: "标准交响序", en: "Philharmonic" },
                            { k: "chamber_strings_first", zh: "室内乐弦乐优先", en: "Strings First" }
                        ]
                        delegate: Rectangle {
                            id: ordChip
                            required property var modelData
                            readonly property bool act: mode2Root.studio.scoreOrderPreset === ordChip.modelData.k
                            Layout.fillWidth: true; height: 24; radius: 5
                            color: act ? mode2Root.studio.chipActiveBg : (ordChipMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg)
                            border.width: 1
                            border.color: act ? mode2Root.studio.chipActiveBorder : mode2Root.studio.lineCol
                            Text {
                                anchors.centerIn: parent; width: parent.width - 8
                                horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight
                                text: mode2Root.studio.tr(ordChip.modelData.zh, ordChip.modelData.en)
                                font.family: mode2Root.studio.uiFont; font.pixelSize: 10
                                font.bold: ordChip.act
                                color: ordChip.act ? mode2Root.studio.chipActiveText : mode2Root.studio.textPrimary
                            }
                            MouseArea {
                                id: ordChipMa
                                anchors.fill: parent; enabled: !mode2Root.studio.controller.sidecarBusy; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                onClicked: mode2Root.studio.scoreOrderPreset = ordChip.modelData.k
                            }
                        }
                    }
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Rectangle {
                        Layout.fillWidth: true; height: 30; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: stdOrdMa.containsMouse ? mode2Root.studio.accentHover : mode2Root.studio.accentCol
                        Text { anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("标准化总谱顺序与括号", "Standardize Order"); font.family: mode2Root.studio.uiFont; font.pixelSize: 12; font.bold: true; color: "#FFFFFF" }
                        MouseArea { id: stdOrdMa; objectName: "standardizeOrderBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runStandardizeOrderOnCurrent(mode2Root.studio.scoreOrderPreset, true, !mode2Root.studio.controller.preferSaveAsCopy) }
                    }
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Rectangle {
                        Layout.fillWidth: true; height: 30; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: redNewMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("生成独立钢琴缩谱", "Standalone Piano Red."); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.textPrimary }
                        MouseArea { id: redNewMa; objectName: "pianoReductionStandaloneBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runPianoReductionOnCurrent(false, true, false) }
                    }
                    Rectangle {
                        Layout.fillWidth: true; height: 30; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: redAppMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("附加缩谱至总谱底", "Append Red. to Score"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.textPrimary }
                        MouseArea { id: redAppMa; objectName: "pianoReductionAppendBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runPianoReductionOnCurrent(true, true, !mode2Root.studio.controller.preferSaveAsCopy) }
                    }
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Rectangle {
                        Layout.fillWidth: true; height: 30; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: instAnMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("编制与音域体检", "Instrumentation Audit"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.textPrimary }
                        MouseArea { id: instAnMa; objectName: "analyzeInstrumentationBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runAnalyzeInstrumentationOnCurrent(mode2Root.studio.deskRosterPreset) }
                    }
                    Rectangle {
                        Layout.fillWidth: true; height: 30; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: instPdfMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("导出编制单 PDF", "Roster PDF"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.textPrimary }
                        MouseArea { id: instPdfMa; objectName: "exportInstrumentationPdfBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runExportInstrumentationPdfOnCurrent(mode2Root.studio.deskRosterPreset) }
                    }
                }
                Rectangle {
                    visible: mode2Root.studio.controller.instrumentationReport.daniels_shorthand !== undefined
                    Layout.fillWidth: true
                    implicitHeight: instResTxt.implicitHeight + 12
                    radius: 6
                    color: Number(mode2Root.studio.controller.instrumentationReport.range_warnings_count || 0) === 0 ? mode2Root.studio.okBg : mode2Root.studio.warnBg
                    border.width: 1
                    border.color: Number(mode2Root.studio.controller.instrumentationReport.range_warnings_count || 0) === 0 ? mode2Root.studio.okBorder : mode2Root.studio.warnBorder
                    Text {
                        id: instResTxt
                        anchors.fill: parent; anchors.margins: 6; wrapMode: Text.WordWrap
                        text: mode2Root.studio.zh ? String(mode2Root.studio.controller.instrumentationReport.summary_zh || "") : String(mode2Root.studio.controller.instrumentationReport.summary_en || "")
                        font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true
                        color: Number(mode2Root.studio.controller.instrumentationReport.range_warnings_count || 0) === 0 ? mode2Root.studio.okText : mode2Root.studio.warnText
                    }
                }
            }
        }

        // (Librarian Card 10 relocated to hero top of Publishing section above)

        // Librarian Card 11 (v0.9.5): Courtesy Accidentals Hygiene, Portable Bowing Package (.gmbow) & Percussion Planner
        Rectangle {
            visible: mode2Root.studio.showLibrarianTab && mode2Root.studio.showPublishingTools && (mode2Root.studio.publishingCategory === "all" || mode2Root.studio.publishingCategory === "audit")
            Layout.fillWidth: true
            implicitHeight: v095CardIn.implicitHeight + 22
            radius: 8; color: mode2Root.studio.cardBg; border.width: 1; border.color: mode2Root.studio.lineCol

            ColumnLayout {
                id: v095CardIn
                anchors.fill: parent; anchors.margins: 12; spacing: 8

                Text {
                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                    text: mode2Root.studio.tr("礼貌记号清理 · 首席弓法包 · 打击乐排兵", "Courtesy Hygiene · Bowing Package · Percussion Plan")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 14; font.bold: true; color: mode2Root.studio.textPrimary
                }
                Text {
                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                    text: mode2Root.studio.tr("自动补全跨小节与转调后的礼貌临时记号并整理渐强弱线；跨版本导出与导入首席弓法包；计算打击乐最少乐手排兵与定音鼓调音表。", "Insert courtesy accidentals and clean hairpins, transfer portable concertmaster bowing packages across editions, and compute optimal percussion player and timpani tuning plans.")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.textSecondary
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Repeater {
                        model: [
                            { k: "parentheses", zh: "括号礼貌记号 (♮)", en: "Parenthesized (♮)" },
                            { k: "plain", zh: "无括号记号 ♮", en: "Plain Courtesy" }
                        ]
                        delegate: Rectangle {
                            id: hygStyleChip
                            required property var modelData
                            readonly property bool act: mode2Root.studio.hygieneStyle === hygStyleChip.modelData.k
                            Layout.fillWidth: true; height: 24; radius: 5
                            color: act ? mode2Root.studio.chipActiveBg : (hygStMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg)
                            border.width: 1; border.color: act ? mode2Root.studio.chipActiveBorder : mode2Root.studio.lineCol
                            Text {
                                anchors.centerIn: parent; width: parent.width - 8
                                horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight
                                text: mode2Root.studio.tr(hygStyleChip.modelData.zh, hygStyleChip.modelData.en)
                                font.family: mode2Root.studio.uiFont; font.pixelSize: 10; font.bold: hygStyleChip.act
                                color: hygStyleChip.act ? mode2Root.studio.chipActiveText : mode2Root.studio.textPrimary
                            }
                            MouseArea { id: hygStMa; anchors.fill: parent; enabled: !mode2Root.studio.controller.sidecarBusy; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.hygieneStyle = hygStyleChip.modelData.k }
                        }
                    }
                }
                Rectangle {
                    Layout.fillWidth: true; height: 32; radius: 6
                    opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                    color: hygGoMa.containsMouse ? mode2Root.studio.accentHover : mode2Root.studio.accentCol
                    Text { anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("礼貌记号与力度清理", "Courtesy & Hygiene"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: "#FFFFFF" }
                    MouseArea { id: hygGoMa; objectName: "notationHygieneBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runNotationHygieneOnCurrent(mode2Root.studio.hygieneStyle, !mode2Root.studio.controller.preferSaveAsCopy) }
                }
                Rectangle {
                    visible: mode2Root.studio.controller.hygieneReport.courtesy_added !== undefined
                    Layout.fillWidth: true; implicitHeight: hygResTxt.implicitHeight + 10; radius: 6
                    color: mode2Root.studio.okBg; border.width: 1; border.color: mode2Root.studio.okBorder
                    Text { id: hygResTxt; anchors.fill: parent; anchors.margins: 5; wrapMode: Text.WordWrap; text: mode2Root.studio.zh ? String(mode2Root.studio.controller.hygieneReport.summary_zh || "") : String(mode2Root.studio.controller.hygieneReport.summary_en || ""); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.okText }
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Rectangle {
                        Layout.fillWidth: true; height: 30; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: bowExpMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("导出弓法包", "Export Bowings"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.textPrimary }
                        MouseArea { id: bowExpMa; objectName: "exportBowingPkgBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runExportBowingTemplateOnCurrent("", "", "") }
                    }
                    Rectangle {
                        Layout.fillWidth: true; height: 30; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: bowImpMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("导入弓法包…", "Import Bowings…"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.textPrimary }
                        MouseArea {
                            id: bowImpMa; objectName: "importBowingPkgBtn"; anchors.fill: parent; hoverEnabled: true
                            enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                var fp = mode2Root.studio.controller.pickLocalFile(mode2Root.studio.tr("选择首席弓法包 (.gmbow.json)", "Select Bowing Package (.gmbow.json)"), "Bowing Package (*.gmbow.json *.json)")
                                if (fp.length > 0) mode2Root.studio.controller.runImportBowingTemplateOnCurrent(fp, false, true, !mode2Root.studio.controller.preferSaveAsCopy)
                            }
                        }
                    }
                }
                Rectangle {
                    visible: mode2Root.studio.controller.bowingTemplateReport.summary_zh !== undefined
                    Layout.fillWidth: true; implicitHeight: bowResTxt.implicitHeight + 10; radius: 6
                    color: mode2Root.studio.okBg; border.width: 1; border.color: mode2Root.studio.okBorder
                    Text { id: bowResTxt; anchors.fill: parent; anchors.margins: 5; wrapMode: Text.WordWrap; text: mode2Root.studio.zh ? String(mode2Root.studio.controller.bowingTemplateReport.summary_zh || "") : String(mode2Root.studio.controller.bowingTemplateReport.summary_en || ""); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.okText }
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Rectangle {
                        Layout.fillWidth: true; height: 30; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: percAnMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("打击乐排兵", "Percussion Plan"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.textPrimary }
                        MouseArea { id: percAnMa; objectName: "analyzePercussionBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runAnalyzePercussionOnCurrent(2) }
                    }
                    Rectangle {
                        Layout.fillWidth: true; height: 30; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: percPdfMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("导出排兵单 PDF", "Assignment PDF"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.textPrimary }
                        MouseArea { id: percPdfMa; objectName: "exportPercussionPdfBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runExportPercussionPdfOnCurrent(2) }
                    }
                }
                Rectangle {
                    visible: mode2Root.studio.controller.percussionReport.total_players_incl_timpani !== undefined
                    Layout.fillWidth: true; implicitHeight: percResTxt.implicitHeight + 10; radius: 6
                    color: Number(mode2Root.studio.controller.percussionReport.tight_retuning_count || 0) > 0 ? mode2Root.studio.warnBg : mode2Root.studio.okBg
                    border.width: 1
                    border.color: Number(mode2Root.studio.controller.percussionReport.tight_retuning_count || 0) > 0 ? mode2Root.studio.warnBorder : mode2Root.studio.okBorder
                    Text {
                        id: percResTxt; anchors.fill: parent; anchors.margins: 5; wrapMode: Text.WordWrap
                        text: mode2Root.studio.zh ? String(mode2Root.studio.controller.percussionReport.summary_zh || "") : String(mode2Root.studio.controller.percussionReport.summary_en || "")
                        font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true
                        color: Number(mode2Root.studio.controller.percussionReport.tight_retuning_count || 0) > 0 ? mode2Root.studio.warnText : mode2Root.studio.okText
                    }
                }
            }
        }

        // Librarian Card 12 (v0.9.6): Conductor Timing Roadmap, String Bowing Integrity & Enharmonic Simplifier
        Rectangle {
            visible: mode2Root.studio.showLibrarianTab && mode2Root.studio.showPublishingTools && (mode2Root.studio.publishingCategory === "all" || mode2Root.studio.publishingCategory === "audit")
            Layout.fillWidth: true
            implicitHeight: v096CardIn.implicitHeight + 22
            radius: 8; color: mode2Root.studio.cardBg; border.width: 1; border.color: mode2Root.studio.lineCol

            ColumnLayout {
                id: v096CardIn
                anchors.fill: parent; anchors.margins: 12; spacing: 8

                Text {
                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                    text: mode2Root.studio.tr("指挥时序蓝图 · 弓法拨奏质检 · 等音简化", "Conductor Roadmap · Bowing Audit · Enharmonic Simplify")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 14; font.bold: true; color: mode2Root.studio.textPrimary
                }
                Text {
                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                    text: mode2Root.studio.tr("生成每个排练号/变拍/变速节点的精准 MM:SS 计时蓝图与指挥台 PDF；核查弦乐拨奏未闭环 (pizz.→arco) 与跨声部逆弓冲突；实音不变简化 7♯/7♭ 极端调号与重升降记号。", "Compute exact MM:SS conductor roadmap & podium PDF, audit string pizz/arco contradictions & cross-section bow conflicts, and simplify extreme keys (7#/7b) & double accidentals.")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.textSecondary
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Rectangle {
                        Layout.fillWidth: true; height: 30; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: rdmAnMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("指挥时序蓝图", "Conductor Roadmap"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.textPrimary }
                        MouseArea { id: rdmAnMa; objectName: "conductorRoadmapBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runConductorRoadmapOnCurrent(24) }
                    }
                    Rectangle {
                        Layout.fillWidth: true; height: 30; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: rdmPdfMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("导出蓝图 PDF", "Roadmap PDF"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.textPrimary }
                        MouseArea { id: rdmPdfMa; objectName: "exportConductorRoadmapPdfBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runExportConductorRoadmapPdfOnCurrent(24) }
                    }
                }
                Rectangle {
                    visible: mode2Root.studio.controller.conductorRoadmapReport.total_bars !== undefined
                    Layout.fillWidth: true; implicitHeight: rdmResTxt.implicitHeight + 10; radius: 6
                    color: mode2Root.studio.okBg; border.width: 1; border.color: mode2Root.studio.okBorder
                    Text { id: rdmResTxt; anchors.fill: parent; anchors.margins: 5; wrapMode: Text.WordWrap; text: mode2Root.studio.zh ? String(mode2Root.studio.controller.conductorRoadmapReport.summary_zh || "") : String(mode2Root.studio.controller.conductorRoadmapReport.summary_en || ""); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.okText }
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Rectangle {
                        Layout.fillWidth: true; height: 30; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: bowAudMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("弓法/拨奏质检", "Audit Bowings"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.textPrimary }
                        MouseArea { id: bowAudMa; objectName: "auditBowingsBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runAuditStringBowingsOnCurrent(false, !mode2Root.studio.controller.preferSaveAsCopy) }
                    }
                    Rectangle {
                        Layout.fillWidth: true; height: 30; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: bowFixMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("补全遗漏 arco", "Fix Missing arco"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.textPrimary }
                        MouseArea { id: bowFixMa; objectName: "autoFixArcoBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runAuditStringBowingsOnCurrent(true, !mode2Root.studio.controller.preferSaveAsCopy) }
                    }
                }
                Rectangle {
                    visible: mode2Root.studio.controller.bowingAuditReport.total_issues !== undefined
                    Layout.fillWidth: true; implicitHeight: bowAudTxt.implicitHeight + 10; radius: 6
                    color: Number(mode2Root.studio.controller.bowingAuditReport.p0_contradictions || 0) > 0 ? mode2Root.studio.errBg : (Number(mode2Root.studio.controller.bowingAuditReport.total_issues || 0) > 0 ? mode2Root.studio.warnBg : mode2Root.studio.okBg)
                    border.width: 1
                    border.color: Number(mode2Root.studio.controller.bowingAuditReport.p0_contradictions || 0) > 0 ? mode2Root.studio.errBorder : (Number(mode2Root.studio.controller.bowingAuditReport.total_issues || 0) > 0 ? mode2Root.studio.warnBorder : mode2Root.studio.okBorder)
                    Text {
                        id: bowAudTxt; anchors.fill: parent; anchors.margins: 5; wrapMode: Text.WordWrap
                        text: mode2Root.studio.zh ? String(mode2Root.studio.controller.bowingAuditReport.summary_zh || "") : String(mode2Root.studio.controller.bowingAuditReport.summary_en || "")
                        font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true
                        color: Number(mode2Root.studio.controller.bowingAuditReport.p0_contradictions || 0) > 0 ? mode2Root.studio.errText : (Number(mode2Root.studio.controller.bowingAuditReport.total_issues || 0) > 0 ? mode2Root.studio.warnText : mode2Root.studio.okText)
                    }
                }
                Rectangle {
                    Layout.fillWidth: true; height: 32; radius: 6
                    opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                    color: enhGoMa.containsMouse ? mode2Root.studio.accentHover : mode2Root.studio.accentCol
                    Text { anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("简化极端调号与重升降", "Simplify Keys & Enharmonics"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: "#FFFFFF" }
                    MouseArea { id: enhGoMa; objectName: "simplifyEnharmonicsBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runSimplifyEnharmonicsOnCurrent(true, !mode2Root.studio.controller.preferSaveAsCopy) }
                }
                Rectangle {
                    visible: mode2Root.studio.controller.enharmonicReport.keys_simplified !== undefined
                    Layout.fillWidth: true; implicitHeight: enhResTxt.implicitHeight + 10; radius: 6
                    color: mode2Root.studio.okBg; border.width: 1; border.color: mode2Root.studio.okBorder
                    Text { id: enhResTxt; anchors.fill: parent; anchors.margins: 5; wrapMode: Text.WordWrap; text: mode2Root.studio.zh ? String(mode2Root.studio.controller.enharmonicReport.summary_zh || "") : String(mode2Root.studio.controller.enharmonicReport.summary_en || ""); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.okText }
                }
            }
        }

        // Librarian Card 13 (v0.9.7): Orchestral Playability/Breaths, Part Back-Propagator & Concert Program Matrix
        Rectangle {
            visible: mode2Root.studio.showLibrarianTab && mode2Root.studio.showPublishingTools && (mode2Root.studio.publishingCategory === "all" || mode2Root.studio.publishingCategory === "audit")
            Layout.fillWidth: true
            implicitHeight: playCardIn.implicitHeight + 22
            radius: 8; color: mode2Root.studio.cardBg; border.width: 1; border.color: mode2Root.studio.lineCol

            ColumnLayout {
                id: playCardIn
                anchors.fill: parent; anchors.margins: 12; spacing: 8

                Text { Layout.fillWidth: true; wrapMode: Text.WordWrap;
                    text: mode2Root.studio.tr("音域与管乐换气 · 分谱回写 · 音乐会换场单", "Playability & Breaths · Back-Prop · Program")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 14; font.bold: true; color: mode2Root.studio.textPrimary
                }
                Text {
                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                    text: mode2Root.studio.tr("按实音 MIDI 核查全团物理音域与管乐连续吹奏缺气段落（支持一键插换气记号）；将分谱修订无损回写至总谱；或汇总多部曲目生成音乐会总时长与舞台换场矩阵 PDF。", "Audit sounding-MIDI ranges & wind/brass breath windows (+ auto-breaths), back-propagate edited parts into Full Score, or build multi-work Concert Program & Stage Changeover PDF.")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.textSecondary
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Rectangle {
                        Layout.fillWidth: true; height: 32; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: playAudMa.containsMouse ? mode2Root.studio.accentHover : mode2Root.studio.accentCol
                        Text { anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("音域与换气质检", "Range & Breaths"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: "#FFFFFF" }
                        MouseArea { id: playAudMa; objectName: "auditPlayabilityBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runAuditPlayabilityOnCurrent(12.0, false, !mode2Root.studio.controller.preferSaveAsCopy) }
                    }
                    Rectangle {
                        Layout.fillWidth: true; height: 32; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: playBrMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("自动插换气记号", "Insert Breaths"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.textPrimary }
                        MouseArea { id: playBrMa; objectName: "autoBreathsBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runAuditPlayabilityOnCurrent(12.0, true, !mode2Root.studio.controller.preferSaveAsCopy) }
                    }
                }
                Rectangle {
                    visible: mode2Root.studio.controller.playabilityReport.parts_audited !== undefined
                    Layout.fillWidth: true; implicitHeight: playResTxt.implicitHeight + 10; radius: 6
                    color: Number(mode2Root.studio.controller.playabilityReport.p0_out_of_range || 0) > 0 ? mode2Root.studio.errBg : (Number(mode2Root.studio.controller.playabilityReport.total_issues || 0) > 0 ? mode2Root.studio.warnBg : mode2Root.studio.okBg)
                    border.width: 1
                    border.color: Number(mode2Root.studio.controller.playabilityReport.p0_out_of_range || 0) > 0 ? mode2Root.studio.errBorder : (Number(mode2Root.studio.controller.playabilityReport.total_issues || 0) > 0 ? mode2Root.studio.warnBorder : mode2Root.studio.okBorder)
                    Text {
                        id: playResTxt; anchors.fill: parent; anchors.margins: 5; wrapMode: Text.WordWrap
                        text: mode2Root.studio.zh ? String(mode2Root.studio.controller.playabilityReport.summary_zh || "") : String(mode2Root.studio.controller.playabilityReport.summary_en || "")
                        font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true
                        color: Number(mode2Root.studio.controller.playabilityReport.p0_out_of_range || 0) > 0 ? mode2Root.studio.errText : (Number(mode2Root.studio.controller.playabilityReport.total_issues || 0) > 0 ? mode2Root.studio.warnText : mode2Root.studio.okText)
                    }
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Rectangle {
                        Layout.fillWidth: true; height: 32; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: bpMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("分谱回写总谱…", "Part → Score…"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.textPrimary }
                        MouseArea {
                            id: bpMa; objectName: "backpropPartBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                var fp = mode2Root.studio.controller.pickLocalFile(mode2Root.studio.tr("选择已修订的单个分谱 (.musicxml / .mxl)", "Select Edited Part (.musicxml / .mxl)"), "MusicXML (*.musicxml *.xml *.mxl)")
                                if (fp.length > 0) mode2Root.studio.controller.runBackpropPartToScoreOnCurrent(fp, "", "bowings_and_dynamics", false, !mode2Root.studio.controller.preferSaveAsCopy)
                            }
                        }
                    }
                    Rectangle {
                        Layout.fillWidth: true; height: 32; radius: 6
                        opacity: !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: progMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("换场单 PDF…", "Program PDF…"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.textPrimary }
                        MouseArea {
                            id: progMa; objectName: "concertProgramPdfBtn"; anchors.fill: parent; hoverEnabled: true; enabled: !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                var fs = mode2Root.studio.controller.pickLocalFiles(mode2Root.studio.tr("按演出顺序选择音乐会曲目 (.musicxml / .mxl)", "Select Concert Works in Program Order"), "MusicXML (*.musicxml *.xml *.mxl)")
                                if (fs.length > 0) mode2Root.studio.controller.runExportConcertProgramPdf(fs, mode2Root.studio.tr("交响乐季音乐会节目单", "Subscription Concert Program"), Math.max(1, Math.floor(fs.length / 2)), 20, mode2Root.studio.deskRosterPreset)
                            }
                        }
                    }
                }
                Rectangle {
                    visible: mode2Root.studio.controller.backpropReport.measures_matched !== undefined
                    Layout.fillWidth: true; implicitHeight: bpResTxt.implicitHeight + 10; radius: 6
                    color: mode2Root.studio.okBg; border.width: 1; border.color: mode2Root.studio.okBorder
                    Text { id: bpResTxt; anchors.fill: parent; anchors.margins: 5; wrapMode: Text.WordWrap; text: mode2Root.studio.zh ? String(mode2Root.studio.controller.backpropReport.summary_zh || "") : String(mode2Root.studio.controller.backpropReport.summary_en || ""); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.okText }
                }
                Rectangle {
                    visible: mode2Root.studio.controller.concertProgramReport.work_count !== undefined
                    Layout.fillWidth: true; implicitHeight: progResTxt.implicitHeight + 10; radius: 6
                    color: mode2Root.studio.okBg; border.width: 1; border.color: mode2Root.studio.okBorder
                    Text { id: progResTxt; anchors.fill: parent; anchors.margins: 5; wrapMode: Text.WordWrap; text: mode2Root.studio.zh ? String(mode2Root.studio.controller.concertProgramReport.summary_zh || "") : String(mode2Root.studio.controller.concertProgramReport.summary_en || ""); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.okText }
                }
            }
        }

        // Librarian Card 14 (v0.9.8): Doubling/Mute Changeover Auditor, Score->Part Errata Auto-Fix & Click-Track MIDI
        Rectangle {
            visible: mode2Root.studio.showLibrarianTab && mode2Root.studio.showPublishingTools && (mode2Root.studio.publishingCategory === "all" || mode2Root.studio.publishingCategory === "audit")
            Layout.fillWidth: true
            implicitHeight: v098CardIn.implicitHeight + 22
            radius: 8; color: mode2Root.studio.cardBg; border.width: 1; border.color: mode2Root.studio.lineCol

            ColumnLayout {
                id: v098CardIn
                anchors.fill: parent; anchors.margins: 12; spacing: 8

                Text { Layout.fillWidth: true; wrapMode: Text.WordWrap;
                    text: mode2Root.studio.tr("换乐器/弱音器 · 总谱勘误修复 · 节拍轨 MIDI", "Doubling/Mutes · Errata Fix · Click-Track MIDI")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 14; font.bold: true; color: mode2Root.studio.textPrimary
                }
                Text {
                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                    text: mode2Root.studio.tr("按真实秒数核查木管换乐器与铜管/弦乐弱音器切换窗口（支持自动插预备提示与导出提示单 PDF）；依据权威总谱一键修复当前分谱勘误；或按真实反复结构导出指挥排练节拍轨与排练号标准 MIDI。", "Audit woodwind doublings & brass/string mute changeover seconds (+ prep cues & PDF), auto-apply authoritative Full Score errata fixes to current part, or export expanded Rehearsal Click-Track & Tempo-Map MIDI.")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.textSecondary
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Rectangle {
                        Layout.fillWidth: true; height: 32; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: dblAudMa.containsMouse ? mode2Root.studio.accentHover : mode2Root.studio.accentCol
                        Text { anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("换乐器/弱音器质检", "Audit Doubling"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: "#FFFFFF" }
                        MouseArea { id: dblAudMa; objectName: "auditDoublingMutesBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runAuditDoublingMutesOnCurrent(false, false, !mode2Root.studio.controller.preferSaveAsCopy) }
                    }
                    Rectangle {
                        Layout.fillWidth: true; height: 32; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: dblPrepMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("自动插预备提示", "Auto Prep Cues"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.textPrimary }
                        MouseArea { id: dblPrepMa; objectName: "autoPrepCuesBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runAuditDoublingMutesOnCurrent(true, false, !mode2Root.studio.controller.preferSaveAsCopy) }
                    }
                    Rectangle {
                        Layout.fillWidth: true; height: 32; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: dblPdfMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("切换提示单 PDF", "Cue Sheet PDF"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.textPrimary }
                        MouseArea { id: dblPdfMa; objectName: "doublingMutePdfBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runExportDoublingMutePdfOnCurrent() }
                    }
                }
                Rectangle {
                    visible: mode2Root.studio.controller.doublingMuteReport.total_changeovers !== undefined
                    Layout.fillWidth: true; implicitHeight: dblResTxt.implicitHeight + 10; radius: 6
                    color: Number(mode2Root.studio.controller.doublingMuteReport.p0_impossible || 0) > 0 ? mode2Root.studio.errBg : (Number(mode2Root.studio.controller.doublingMuteReport.p1_tight || 0) > 0 ? mode2Root.studio.warnBg : mode2Root.studio.okBg)
                    border.width: 1
                    border.color: Number(mode2Root.studio.controller.doublingMuteReport.p0_impossible || 0) > 0 ? mode2Root.studio.errBorder : (Number(mode2Root.studio.controller.doublingMuteReport.p1_tight || 0) > 0 ? mode2Root.studio.warnBorder : mode2Root.studio.okBorder)
                    Text {
                        id: dblResTxt; anchors.fill: parent; anchors.margins: 5; wrapMode: Text.WordWrap
                        text: mode2Root.studio.zh ? String(mode2Root.studio.controller.doublingMuteReport.summary_zh || "") : String(mode2Root.studio.controller.doublingMuteReport.summary_en || "")
                        font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true
                        color: Number(mode2Root.studio.controller.doublingMuteReport.p0_impossible || 0) > 0 ? mode2Root.studio.errText : (Number(mode2Root.studio.controller.doublingMuteReport.p1_tight || 0) > 0 ? mode2Root.studio.warnText : mode2Root.studio.okText)
                    }
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Rectangle {
                        Layout.fillWidth: true; height: 32; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: efixMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("按总谱修复勘误…", "Fix Errata…"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.textPrimary }
                        MouseArea {
                            id: efixMa; objectName: "applyErrataFixesBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                var fp = mode2Root.studio.controller.pickLocalFile(mode2Root.studio.tr("选择权威总谱 (.musicxml / .mxl)", "Select Authoritative Full Score (.musicxml / .mxl)"), "MusicXML (*.musicxml *.xml *.mxl)")
                                if (fp.length > 0) mode2Root.studio.controller.runApplyErrataFixesOnCurrent(fp, "", "rehearsal_mark,time_signature,key_signature,tempo,dynamics", false, !mode2Root.studio.controller.preferSaveAsCopy)
                            }
                        }
                    }
                    Rectangle {
                        Layout.fillWidth: true; height: 32; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: clkMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("导出节拍轨 MIDI", "Click-Track MIDI"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.textPrimary }
                        MouseArea { id: clkMa; objectName: "exportClickTrackMidiBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runExportClickTrackMidiOnCurrent(1, true, true) }
                    }
                }
                Rectangle {
                    visible: mode2Root.studio.controller.errataFixReport.measures_compared !== undefined
                    Layout.fillWidth: true; implicitHeight: efixResTxt.implicitHeight + 10; radius: 6
                    color: mode2Root.studio.okBg; border.width: 1; border.color: mode2Root.studio.okBorder
                    Text { id: efixResTxt; anchors.fill: parent; anchors.margins: 5; wrapMode: Text.WordWrap; text: mode2Root.studio.zh ? String(mode2Root.studio.controller.errataFixReport.summary_zh || "") : String(mode2Root.studio.controller.errataFixReport.summary_en || ""); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.okText }
                }
                Rectangle {
                    visible: mode2Root.studio.controller.clickTrackReport.total_clicks !== undefined
                    Layout.fillWidth: true; implicitHeight: clkResTxt.implicitHeight + 10; radius: 6
                    color: mode2Root.studio.okBg; border.width: 1; border.color: mode2Root.studio.okBorder
                    Text { id: clkResTxt; anchors.fill: parent; anchors.margins: 5; wrapMode: Text.WordWrap; text: mode2Root.studio.zh ? String(mode2Root.studio.controller.clickTrackReport.summary_zh || "") : String(mode2Root.studio.controller.clickTrackReport.summary_en || ""); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.okText }
                }
            }
        }

        // Librarian Card 15 (v0.9.9): Multi-Measure Rest & Tacet Optimizer, Excerpt Extractor & Tour Archive Packager
        Rectangle {
            visible: mode2Root.studio.showLibrarianTab && mode2Root.studio.showPublishingTools && (mode2Root.studio.publishingCategory === "all" || mode2Root.studio.publishingCategory === "archive")
            Layout.fillWidth: true
            implicitHeight: v099CardIn.implicitHeight + 22
            radius: 8; color: mode2Root.studio.cardBg; border.width: 1; border.color: mode2Root.studio.lineCol

            ColumnLayout {
                id: v099CardIn
                anchors.fill: parent; anchors.margins: 12; spacing: 8

                Text { Layout.fillWidth: true; wrapMode: Text.WordWrap;
                    text: mode2Root.studio.tr("多小节休止 · 考团选段 · 巡演谱库归档", "Multi-Rest · Excerpt Extractor · Tour Archive")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 14; font.bold: true; color: mode2Root.studio.textPrimary
                }
                Text {
                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                    text: mode2Root.studio.tr("按指挥地标（排练号、速度、拍号、调号、延长号与反复）重建多小节休止并标 TACET；抽离考团或分声部选段；或打包总谱、全套分谱与谱库出入库清单归档 ZIP。", "Rebuild landmark-safe multi-measure rests (+ TACET), extract audition/sectional excerpts, or package a complete Tour & Library Archive ZIP with Check-In/Out Manifest PDF.")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.textSecondary
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Rectangle {
                        Layout.fillWidth: true; height: 32; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: mrOptMa.containsMouse ? mode2Root.studio.accentHover : mode2Root.studio.accentCol
                        Text { anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("安全重建多小节休止", "Optimize Multi-Rests"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: "#FFFFFF" }
                        MouseArea { id: mrOptMa; objectName: "optimizeMultirestsBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runOptimizeMultirestsOnCurrent(2, 16, true, !mode2Root.studio.controller.preferSaveAsCopy) }
                    }
                    Rectangle {
                        Layout.fillWidth: true; height: 32; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: excMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("抽离选段 (按选区)…", "Extract Excerpt…"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.textPrimary }
                        MouseArea {
                            id: excMa; objectName: "extractExcerptBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor
                            onClicked: mode2Root.studio.controller.runExtractExcerptOnCurrent(0, 0, "", true, "", 0)
                        }
                    }
                }
                Rectangle {
                    visible: mode2Root.studio.controller.multirestReport.parts_processed !== undefined
                    Layout.fillWidth: true; implicitHeight: mrResTxt.implicitHeight + 10; radius: 6
                    color: mode2Root.studio.okBg; border.width: 1; border.color: mode2Root.studio.okBorder
                    Text { id: mrResTxt; anchors.fill: parent; anchors.margins: 5; wrapMode: Text.WordWrap; text: mode2Root.studio.zh ? String(mode2Root.studio.controller.multirestReport.summary_zh || "") : String(mode2Root.studio.controller.multirestReport.summary_en || ""); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.okText }
                }
                Rectangle {
                    visible: mode2Root.studio.controller.excerptReport.bars_extracted !== undefined
                    Layout.fillWidth: true; implicitHeight: excResTxt.implicitHeight + 10; radius: 6
                    color: mode2Root.studio.okBg; border.width: 1; border.color: mode2Root.studio.okBorder
                    Text { id: excResTxt; anchors.fill: parent; anchors.margins: 5; wrapMode: Text.WordWrap; text: mode2Root.studio.zh ? String(mode2Root.studio.controller.excerptReport.summary_zh || "") : String(mode2Root.studio.controller.excerptReport.summary_en || ""); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.okText }
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Rectangle {
                        Layout.fillWidth: true; height: 32; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: libPdfMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("谱库清单 PDF", "Manifest PDF"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.textPrimary }
                        MouseArea { id: libPdfMa; objectName: "libraryManifestPdfBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runExportLibraryManifestPdfOnCurrent(mode2Root.studio.deskRosterPreset, "", "") }
                    }
                    Rectangle {
                        Layout.fillWidth: true; height: 32; radius: 6
                        opacity: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: tourZipMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("巡演谱库 ZIP", "Tour Archive ZIP"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.textPrimary }
                        MouseArea { id: tourZipMa; objectName: "tourArchiveZipBtn"; anchors.fill: parent; hoverEnabled: true; enabled: mode2Root.studio.controller.hasScore && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.runExportTourArchiveZipOnCurrent(mode2Root.studio.deskRosterPreset, "", "", true) }
                    }
                }
                Rectangle {
                    visible: mode2Root.studio.controller.tourArchiveReport.archive_code !== undefined
                    Layout.fillWidth: true; implicitHeight: tourResTxt.implicitHeight + 10; radius: 6
                    color: mode2Root.studio.okBg; border.width: 1; border.color: mode2Root.studio.okBorder
                    Text { id: tourResTxt; anchors.fill: parent; anchors.margins: 5; wrapMode: Text.WordWrap; text: mode2Root.studio.zh ? String(mode2Root.studio.controller.tourArchiveReport.summary_zh || "") : String(mode2Root.studio.controller.tourArchiveReport.summary_en || ""); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.okText }
                }
            }
        }


        // Librarian Card 7e (v1.0.0): Berlin Philharmonic Multi-Movement Full-Set Part-Book Publisher
        Rectangle {
            objectName: "partbookPublisherCard"
            visible: mode2Root.studio.showLibrarianTab && mode2Root.studio.showPublishingTools && (mode2Root.studio.publishingCategory === "all" || mode2Root.studio.publishingCategory === "archive")
            Layout.fillWidth: true
            implicitHeight: pbCardIn.implicitHeight + 22
            radius: 8; color: mode2Root.studio.cardBg; border.width: 1; border.color: mode2Root.studio.lineCol

            ColumnLayout {
                id: pbCardIn
                anchors.fill: parent; anchors.margins: 12; spacing: 8

                Text { Layout.fillWidth: true; wrapMode: Text.WordWrap;
                    text: mode2Root.studio.tr("多乐章成套分谱册出版", "Multi-Movement Part-Book Publisher")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 14; font.bold: true; color: mode2Root.studio.textPrimary
                }
                Text {
                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                    text: mode2Root.studio.tr("按标准交响乐团席位跨乐章对齐分谱（兼容多语种乐器名与圆号换管，缺席乐章自动生成 TACET 隔页）；沿用上方纸型与编制，批量生成封面、双面骑马钉分谱册与谱务印单。", "Aligns 1–12 movements into standard orchestral seating order (cross-lingual names, brass crook changes, explicit TACET pages) to publish covers, duplex booklets, and a Print Order Sheet.")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.textSecondary
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    QQC.TextField {
                        id: pbTitleInput; objectName: "pbTitleInput"
                        Layout.fillWidth: true; implicitHeight: 28
                        placeholderText: mode2Root.studio.tr("作品标题（可选，留空自动提取）", "Work title (optional)")
                        font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.textPrimary; placeholderTextColor: mode2Root.studio.textSecondary
                        background: Rectangle { color: mode2Root.studio.fieldBg; radius: 5; border.width: 1; border.color: pbTitleInput.activeFocus ? mode2Root.studio.accentCol : mode2Root.studio.lineCol }
                        Keys.onEscapePressed: mode2Root.studio.releaseEditorFocus()
                    }
                    QQC.TextField {
                        id: pbComposerInput; objectName: "pbComposerInput"
                        Layout.preferredWidth: 118; implicitHeight: 28
                        placeholderText: mode2Root.studio.tr("作曲家（可选）", "Composer")
                        font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.textPrimary; placeholderTextColor: mode2Root.studio.textSecondary
                        background: Rectangle { color: mode2Root.studio.fieldBg; radius: 5; border.width: 1; border.color: pbComposerInput.activeFocus ? mode2Root.studio.accentCol : mode2Root.studio.lineCol }
                        Keys.onEscapePressed: mode2Root.studio.releaseEditorFocus()
                    }
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    QQC.TextField {
                        id: pbOrchInput; objectName: "pbOrchInput"
                        Layout.fillWidth: true; implicitHeight: 28
                        placeholderText: mode2Root.studio.tr("乐团名称（可选）", "Orchestra name (optional)")
                        font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.textPrimary; placeholderTextColor: mode2Root.studio.textSecondary
                        background: Rectangle { color: mode2Root.studio.fieldBg; radius: 5; border.width: 1; border.color: pbOrchInput.activeFocus ? mode2Root.studio.accentCol : mode2Root.studio.lineCol }
                        Keys.onEscapePressed: mode2Root.studio.releaseEditorFocus()
                    }
                    QQC.TextField {
                        id: pbCodeInput; objectName: "pbCodeInput"
                        Layout.preferredWidth: 102; implicitHeight: 28
                        placeholderText: mode2Root.studio.tr("馆藏号", "Archive #")
                        font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.textPrimary; placeholderTextColor: mode2Root.studio.textSecondary
                        background: Rectangle { color: mode2Root.studio.fieldBg; radius: 5; border.width: 1; border.color: pbCodeInput.activeFocus ? mode2Root.studio.accentCol : mode2Root.studio.lineCol }
                        Keys.onEscapePressed: mode2Root.studio.releaseEditorFocus()
                    }
                }
                GracefulMelodyStudioCheckBox {
                    studio: mode2Root.studio; objectName: "pbDuplexChk"; Layout.fillWidth: true; enabled: !mode2Root.studio.controller.sidecarBusy
                    checked: mode2Root.studio.partbookDuplexBooklets
                    text: mode2Root.studio.tr("生成骑马钉双面排页册 (2-up Duplex Booklets)", "Generate 2-up duplex saddle-stitch booklets")
                    onClicked: mode2Root.studio.partbookDuplexBooklets = !mode2Root.studio.partbookDuplexBooklets
                }
                GracefulMelodyStudioCheckBox {
                    studio: mode2Root.studio; objectName: "pbCueChk"; Layout.fillWidth: true; enabled: !mode2Root.studio.controller.sidecarBusy
                    checked: mode2Root.studio.partbookCueNotes
                    text: mode2Root.studio.tr("长休止前自动插入移调提示音 (Cue Notes)", "Auto-insert transposed Cue Notes before entrances")
                    onClicked: mode2Root.studio.partbookCueNotes = !mode2Root.studio.partbookCueNotes
                }
                GracefulMelodyStudioCheckBox {
                    studio: mode2Root.studio; objectName: "pbEngraveChk"; Layout.fillWidth: true; enabled: !mode2Root.studio.controller.sidecarBusy
                    checked: mode2Root.studio.partbookEngravePdf
                    text: mode2Root.studio.tr("调用内置制谱引擎输出高清矢量分谱 PDF", "Engrave full vector notation PDFs via MuseScore")
                    onClicked: mode2Root.studio.partbookEngravePdf = !mode2Root.studio.partbookEngravePdf
                }
                GracefulMelodyStudioCheckBox {
                    studio: mode2Root.studio; objectName: "pbContRehChk"; Layout.fillWidth: true; enabled: !mode2Root.studio.controller.sidecarBusy
                    checked: mode2Root.studio.partbookContinuousRehearsals
                    text: mode2Root.studio.tr("跨乐章连续统一排练号 (A, B, C… 跳过 I)", "Continuous rehearsal letters across movements")
                    onClicked: mode2Root.studio.partbookContinuousRehearsals = !mode2Root.studio.partbookContinuousRehearsals
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Rectangle {
                        Layout.fillWidth: true; height: 32; radius: 6
                        color: pkPbMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text {
                            anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight
                            text: mode2Root.studio.trFmt("选择各乐章 (%1)", "Pick Movements (%1)", [mode2Root.studio.partbookFiles.length])
                            font.family: mode2Root.studio.uiFont; font.pixelSize: 12; color: mode2Root.studio.textPrimary
                        }
                        MouseArea {
                            id: pkPbMa; objectName: "pickPartbookFilesBtn"; anchors.fill: parent; enabled: !mode2Root.studio.controller.sidecarBusy; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                var fs = mode2Root.studio.controller.pickLocalFiles(mode2Root.studio.tr("按乐章顺序选择 1–12 个总谱 (.musicxml / .mxl)", "Select 1–12 Movement Full Scores"), "MusicXML (*.musicxml *.xml *.mxl)")
                                if (fs.length > 0) {
                                    mode2Root.studio.partbookFiles = fs
                                    mode2Root.studio.partbookSelectedSeats = []
                                }
                            }
                        }
                    }
                    Rectangle {
                        Layout.preferredWidth: 112; height: 32; radius: 6
                        opacity: mode2Root.studio.partbookFiles.length > 0 && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: alPbMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text {
                            anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight
                            text: mode2Root.studio.tr("预览席位/TACET", "Preview Stands")
                            font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.textPrimary
                        }
                        MouseArea {
                            id: alPbMa; objectName: "previewPartbookAlignBtn"; anchors.fill: parent; hoverEnabled: true
                            enabled: mode2Root.studio.partbookFiles.length > 0 && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                mode2Root.studio.partbookSelectedSeats = []
                                mode2Root.studio.controller.runPartbookAlign(mode2Root.studio.partbookFiles, mode2Root.studio.deskRosterPreset)
                            }
                        }
                    }
                }
                // Pre-publish seat alignment & single-stand surgical reprint selector (beta8, Qt6 QVariantList-safe)
                ColumnLayout {
                    id: pbAlignPreviewBox
                    objectName: "pbAlignPreviewBox"
                    readonly property var plan: mode2Root.studio.controller.partbookAlignPlan || ({})
                    readonly property var stands: (plan && plan.stands && plan.stands.length !== undefined) ? plan.stands : []
                    readonly property string planKey: String(plan.align_key || "")
                    // R2-01: Bind liveKey to planKey so re-previewing after an in-place same-path file edit always recomputes liveKey!
                    readonly property string liveKey: planKey.length > 0 ? mode2Root.studio.controller.computePartbookAlignKey(mode2Root.studio.partbookFiles, mode2Root.studio.deskRosterPreset) : ""
                    visible: stands.length > 0 && planKey.length > 0 && planKey === liveKey
                    Layout.fillWidth: true; spacing: 5
                    RowLayout {
                        Layout.fillWidth: true; spacing: 6
                        Text {
                            Layout.fillWidth: true; wrapMode: Text.WordWrap
                            text: mode2Root.studio.zh
                                ? ("席位预览（" + pbAlignPreviewBox.stands.length + " 席 · 点击可选单席重印，留空=全团出版）" + (mode2Root.studio.partbookSelectedSeats.length > 0 ? (" · 已选 " + mode2Root.studio.partbookSelectedSeats.length + " 席") : ""))
                                : ("Stands (" + pbAlignPreviewBox.stands.length + " · tap to reprint subset, blank=all)" + (mode2Root.studio.partbookSelectedSeats.length > 0 ? (" · " + mode2Root.studio.partbookSelectedSeats.length + " selected") : ""))
                            font.family: mode2Root.studio.uiFont; font.pixelSize: 10; font.bold: true; color: mode2Root.studio.textSecondary
                        }
                        Rectangle {
                            visible: mode2Root.studio.partbookSelectedSeats.length > 0
                            implicitWidth: clrSeatLbl.implicitWidth + 10; height: 20; radius: 4
                            color: mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                            Text { id: clrSeatLbl; anchors.centerIn: parent; text: mode2Root.studio.tr("全团", "All"); font.family: mode2Root.studio.uiFont; font.pixelSize: 10; color: mode2Root.studio.textPrimary }
                            MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.partbookSelectedSeats = [] }
                        }
                    }
                    Flow {
                        Layout.fillWidth: true; spacing: 4
                        Repeater {
                            model: pbAlignPreviewBox.stands
                            delegate: Rectangle {
                                id: seatChip
                                required property var modelData
                                readonly property string sk: String(modelData.seat_key || "")
                                readonly property bool sel: mode2Root.studio.partbookSelectedSeats.indexOf(sk) >= 0
                                readonly property int tacCnt: (modelData && modelData.tacet_movements && modelData.tacet_movements.length !== undefined) ? Number(modelData.tacet_movements.length) : Number(modelData.tacet_count || 0)
                                implicitWidth: seatLbl.implicitWidth + 10; height: 22; radius: 4
                                color: sel ? mode2Root.studio.chipActiveBg : (seatMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg)
                                border.width: 1; border.color: sel ? mode2Root.studio.chipActiveBorder : mode2Root.studio.lineCol
                                Text {
                                    id: seatLbl; anchors.centerIn: parent
                                    text: String(seatChip.modelData.display_name || seatChip.sk) + (seatChip.tacCnt > 0 ? (" [TACET×" + seatChip.tacCnt + "]") : "")
                                    font.family: mode2Root.studio.uiFont; font.pixelSize: 10; font.bold: seatChip.sel
                                    color: seatChip.sel ? mode2Root.studio.chipActiveText : mode2Root.studio.textPrimary
                                }
                                MouseArea {
                                    id: seatMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                    onClicked: {
                                        var cur = (mode2Root.studio.partbookSelectedSeats || []).slice()
                                        var pos = cur.indexOf(seatChip.sk)
                                        if (pos >= 0) cur.splice(pos, 1)
                                        else if (seatChip.sk.length > 0) cur.push(seatChip.sk)
                                        mode2Root.studio.partbookSelectedSeats = cur
                                    }
                                }
                            }
                        }
                    }
                }
                Rectangle {
                    Layout.fillWidth: true; height: 34; radius: 6
                    opacity: mode2Root.studio.partbookFiles.length > 0 && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                    color: goPbMa.containsMouse ? mode2Root.studio.accentHover : mode2Root.studio.accentCol
                    Text {
                        anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight
                        text: (pbAlignPreviewBox.visible && mode2Root.studio.partbookSelectedSeats.length > 0)
                            ? mode2Root.studio.trFmt("重印已选 %1 席分谱册", "Reprint %1 Stand(s)", [mode2Root.studio.partbookSelectedSeats.length])
                            : (mode2Root.studio.tr("出版全团分谱册 ZIP", "Publish Part-Books"))
                        font.family: mode2Root.studio.uiFont; font.pixelSize: 12; font.bold: true; color: "#FFFFFF"
                    }
                    MouseArea {
                        id: goPbMa; objectName: "publishPartbooksBtn"; anchors.fill: parent; hoverEnabled: true
                        enabled: mode2Root.studio.partbookFiles.length > 0 && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor
                        onClicked: mode2Root.studio.controller.runPublishPartBooks(mode2Root.studio.partbookFiles, mode2Root.studio.layoutPreset, mode2Root.studio.deskRosterPreset, pbTitleInput.text, pbComposerInput.text, pbOrchInput.text, pbCodeInput.text, mode2Root.studio.partbookCueNotes, mode2Root.studio.partbookDuplexBooklets, mode2Root.studio.partbookEngravePdf, mode2Root.studio.partbookContinuousRehearsals, pbAlignPreviewBox.visible ? mode2Root.studio.partbookSelectedSeats : [])
                    }
                }
                Rectangle {
                    id: pbResultBanner
                    readonly property var pbRep: mode2Root.studio.controller.partbookReport || ({})
                    readonly property int pbWarnCount: Array.isArray(pbRep.prep_warnings) ? pbRep.prep_warnings.length : 0
                    readonly property int pbUncertainCount: Number(pbRep.unresolved_omr_uncertain_count || 0)
                    readonly property bool pbHasCaution: pbWarnCount > 0 || pbUncertainCount > 0
                    visible: pbRep.stands_published !== undefined
                    Layout.fillWidth: true; implicitHeight: pbResCol.implicitHeight + 10; radius: 6
                    color: pbHasCaution ? mode2Root.studio.warnBg : mode2Root.studio.okBg
                    border.width: 1; border.color: pbHasCaution ? mode2Root.studio.warnBorder : mode2Root.studio.okBorder
                    ColumnLayout {
                        id: pbResCol
                        anchors.fill: parent; anchors.margins: 6; spacing: 4
                        RowLayout {
                            Layout.fillWidth: true; spacing: 6
                            Text {
                                Layout.fillWidth: true; wrapMode: Text.WordWrap
                                text: mode2Root.studio.zh ? String(pbResultBanner.pbRep.summary_zh || "") : String(pbResultBanner.pbRep.summary_en || "")
                                font.family: mode2Root.studio.uiFont; font.pixelSize: 11
                                color: pbResultBanner.pbHasCaution ? mode2Root.studio.warnText : mode2Root.studio.okText
                            }
                            Rectangle {
                                visible: String(pbResultBanner.pbRep.localZipPath || "").length > 0
                                implicitWidth: pbRevLbl.implicitWidth + 12; height: 24; radius: 5
                                color: mode2Root.studio.cardBg; border.width: 1
                                border.color: pbResultBanner.pbHasCaution ? mode2Root.studio.warnBorder : mode2Root.studio.okBorder
                                Text { id: pbRevLbl; anchors.centerIn: parent; text: mode2Root.studio.tr("定位 ZIP", "Reveal"); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: pbResultBanner.pbHasCaution ? mode2Root.studio.warnText : mode2Root.studio.okText }
                                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.controller.revealFileInExplorer(String(pbResultBanner.pbRep.localZipPath || "")) }
                            }
                        }
                        Text {
                            visible: pbResultBanner.pbHasCaution
                            Layout.fillWidth: true; wrapMode: Text.WordWrap
                            text: {
                                var parts = []
                                if (pbResultBanner.pbWarnCount > 0) {
                                    var firstW = pbResultBanner.pbRep.prep_warnings[0] || ({})
                                    parts.push(mode2Root.studio.zh
                                        ? ("预处理警告 " + pbResultBanner.pbWarnCount + " 项（" + String(firstW.step || "") + "：" + String(firstW.reason || "") + "）")
                                        : ("Prep warnings: " + pbResultBanner.pbWarnCount + " (" + String(firstW.step || "") + ": " + String(firstW.reason || "") + ")"))
                                }
                                if (pbResultBanner.pbUncertainCount > 0) {
                                    parts.push(mode2Root.studio.zh
                                        ? ("未复核 OMR 存疑标记：" + pbResultBanner.pbUncertainCount + " 处")
                                        : ("Unresolved OMR uncertain markers: " + pbResultBanner.pbUncertainCount))
                                }
                                return parts.join(" · ")
                            }
                            font.family: mode2Root.studio.uiFont; font.pixelSize: 10; font.bold: true; color: mode2Root.studio.warnText
                        }
                    }
                }
            }
        }

        // Librarian Card 8 (v0.9.0): Multi-Movement Batch Queue
        Rectangle {
            visible: mode2Root.studio.showLibrarianTab && mode2Root.studio.showPublishingTools && (mode2Root.studio.publishingCategory === "all" || mode2Root.studio.publishingCategory === "archive")
            Layout.fillWidth: true
            implicitHeight: batCardIn.implicitHeight + 22
            radius: 8; color: mode2Root.studio.cardBg; border.width: 1; border.color: mode2Root.studio.lineCol

            ColumnLayout {
                id: batCardIn
                anchors.fill: parent; anchors.margins: 12; spacing: 8

                Text {
                    text: mode2Root.studio.tr("整本多乐章批处理队列", "Multi-Movement Batch Queue")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 14; font.bold: true; color: mode2Root.studio.textPrimary
                }
                Flow {
                    Layout.fillWidth: true; spacing: 5
                    Repeater {
                        model: [
                            { k: "concert_layout", zh: "批量大开本排页", en: "Concert Layout" },
                            { k: "optimize_page_turns", zh: "批量智能翻页", en: "Smart Page Turns" },
                            { k: "renumber_rehearsals", zh: "批量统一排练号", en: "Renumber Marks" },
                            { k: "sync_structural", zh: "批量同步全团标记", en: "Sync Structural" },
                            { k: "standardize_order", zh: "批量总谱顺序标准", en: "Standardize Order" },
                            { k: "preconcert_prepare", zh: "批量一键登台准备", en: "Stage Auto-Prepare" },
                            { k: "notation_hygiene", zh: "批量礼貌记号清理", en: "Notation Hygiene" },
                            { k: "simplify_enharmonics", zh: "批量极端调号等音简化", en: "Simplify Enharmonics" },
                            { k: "auto_breath_marks", zh: "批量管乐自动换气", en: "Auto Breath Marks" },
                            { k: "auto_prep_cues", zh: "批量换乐器/弱音器预备提示", en: "Auto Prep Cues" },
                            { k: "optimize_multirests", zh: "批量安全重建多小节休止", en: "Optimize Multi-Rests" },
                            { k: "concert_score", zh: "批量转实音总谱", en: "Concert Pitch" },
                            { k: "transposed_score", zh: "批量转移调总谱", en: "Transposed Score" },
                            { k: "cue_notes", zh: "批量生成提示音", en: "Cue Notes" },
                            { k: "strip_rehearsal", zh: "批量恢复原典版", en: "Strip Rehearsal" },
                            { k: "substitute_instrument", zh: "批量代吹转换", en: "Substitute Inst" },
                            { k: "errata_batch", zh: "批量分谱勘误", en: "Batch Errata" }
                        ]
                        delegate: Rectangle {
                            id: btTaskChip
                            required property var modelData
                            readonly property bool act: mode2Root.studio.batchTask === modelData.k
                            implicitWidth: btTaskLbl.implicitWidth + 12; height: 24; radius: 5
                            color: act ? mode2Root.studio.chipActiveBg : (btTaskMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg)
                            border.width: 1; border.color: act ? mode2Root.studio.chipActiveBorder : mode2Root.studio.lineCol
                            Text { id: btTaskLbl; anchors.centerIn: parent; text: mode2Root.studio.tr(btTaskChip.modelData.zh, btTaskChip.modelData.en); font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: btTaskChip.act; color: btTaskChip.act ? mode2Root.studio.chipActiveText : mode2Root.studio.textPrimary }
                            MouseArea { id: btTaskMa; anchors.fill: parent; enabled: !mode2Root.studio.controller.sidecarBusy; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.batchTask = btTaskChip.modelData.k }
                        }
                    }
                }
                RowLayout {
                    visible: mode2Root.studio.batchTask === "concert_score" || mode2Root.studio.batchTask === "transposed_score"
                    Layout.fillWidth: true; spacing: 6
                    Rectangle {
                        Layout.fillWidth: true; height: 24; radius: 5
                        color: mode2Root.studio.pitchModeKeylessBrass ? mode2Root.studio.chipActiveBg : (btPitchKbMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg)
                        border.width: 1; border.color: mode2Root.studio.pitchModeKeylessBrass ? mode2Root.studio.chipActiveBorder : mode2Root.studio.lineCol
                        Text {
                            anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight
                            text: (mode2Root.studio.pitchModeKeylessBrass ? "✓ " : "○ ") + (mode2Root.studio.tr("无调号铜管记谱", "Keyless Brass"))
                            font.family: mode2Root.studio.uiFont; font.pixelSize: 10; font.bold: mode2Root.studio.pitchModeKeylessBrass
                            color: mode2Root.studio.pitchModeKeylessBrass ? mode2Root.studio.chipActiveText : mode2Root.studio.textSecondary
                        }
                        MouseArea { id: btPitchKbMa; objectName: "batchPitchKeylessBrassToggle"; anchors.fill: parent; hoverEnabled: true; enabled: !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.pitchModeKeylessBrass = !mode2Root.studio.pitchModeKeylessBrass }
                    }
                }
                RowLayout {
                    visible: mode2Root.studio.batchTask === "optimize_page_turns" || mode2Root.studio.batchTask === "concert_layout"
                    Layout.fillWidth: true; spacing: 5
                    Rectangle {
                        Layout.fillWidth: true; height: 24; radius: 5
                        readonly property bool act: !mode2Root.studio.pageTurnStartOnVerso
                        color: act ? mode2Root.studio.chipActiveBg : (btRecMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg)
                        border.width: 1; border.color: act ? mode2Root.studio.chipActiveBorder : mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("右页起谱 (p.1)", "Recto Start (p.1)"); font.family: mode2Root.studio.uiFont; font.pixelSize: 10; font.bold: parent.act; color: parent.act ? mode2Root.studio.chipActiveText : mode2Root.studio.textSecondary }
                        MouseArea { id: btRecMa; objectName: "batchPageTurnRectoChip"; anchors.fill: parent; hoverEnabled: true; enabled: !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.pageTurnStartOnVerso = false }
                    }
                    Rectangle {
                        Layout.fillWidth: true; height: 24; radius: 5
                        readonly property bool act: mode2Root.studio.pageTurnStartOnVerso
                        color: act ? mode2Root.studio.chipActiveBg : (btVerMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg)
                        border.width: 1; border.color: act ? mode2Root.studio.chipActiveBorder : mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("左页起谱 (p.2)", "Verso Start (p.2)"); font.family: mode2Root.studio.uiFont; font.pixelSize: 10; font.bold: parent.act; color: parent.act ? mode2Root.studio.chipActiveText : mode2Root.studio.textSecondary }
                        MouseArea { id: btVerMa; objectName: "batchPageTurnVersoChip"; anchors.fill: parent; hoverEnabled: true; enabled: !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.pageTurnStartOnVerso = true }
                    }
                }
                ColumnLayout {
                    visible: mode2Root.studio.batchTask === "substitute_instrument"
                    Layout.fillWidth: true; spacing: 5
                    RowLayout {
                        Layout.fillWidth: true; spacing: 6
                        Text {
                            text: mode2Root.studio.tr("目标声部 ID/名称：", "Target Part ID/Name:")
                            font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.textSecondary
                        }
                        Rectangle {
                            Layout.fillWidth: true; height: 26; radius: 5
                            color: mode2Root.studio.fieldBg; border.width: 1; border.color: batchPidInput.activeFocus ? mode2Root.studio.accentCol : mode2Root.studio.lineCol
                            TextInput {
                                id: batchPidInput; objectName: "batchPartIdInput"
                                anchors.fill: parent; anchors.leftMargin: 8; anchors.rightMargin: 8
                                verticalAlignment: TextInput.AlignVCenter; clip: true; selectByMouse: true
                                font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.textPrimary
                                text: mode2Root.studio.batchPartId
                                onTextEdited: {
                                    mode2Root.studio.batchPartIdFromChip = false
                                    mode2Root.studio.batchPartId = text
                                }
                                onTextChanged: {
                                    if (mode2Root.studio.batchPartId !== text) {
                                        mode2Root.studio.batchPartIdFromChip = false
                                        mode2Root.studio.batchPartId = text
                                    }
                                }
                            }
                            Text {
                                anchors.fill: parent; anchors.leftMargin: 8; verticalAlignment: Text.AlignVCenter
                                visible: batchPidInput.text.length === 0
                                text: mode2Root.studio.tr("如 P1 / Clarinet in Bb（留空沿用代吹声部）", "e.g. P1 / Clarinet in Bb (blank=Sub Part)")
                                font.family: mode2Root.studio.uiFont; font.pixelSize: 10; color: mode2Root.studio.textSecondary
                            }
                        }
                    }
                    Flow {
                        visible: mode2Root.studio.controller.partsList.length > 0 && mode2Root.studio.controller.partsList.length <= 8
                        Layout.fillWidth: true; spacing: 4
                        Repeater {
                            model: mode2Root.studio.controller.partsList
                            delegate: Rectangle {
                                id: btPidChip
                                required property int index
                                required property var modelData
                                readonly property string selVal: mode2Root.quickPartSelector(modelData, index)
                                readonly property string pid: String((modelData && modelData.partId) ? modelData.partId : ("P" + (index + 1)))
                                readonly property string nm: String((modelData && modelData.name) ? modelData.name : "").trim()
                                readonly property bool act: mode2Root.studio.batchPartId === selVal || mode2Root.studio.batchPartId === pid || (nm.length > 0 && mode2Root.studio.batchPartId === nm)
                                implicitWidth: Math.min(130, btPidLbl.implicitWidth + 10); height: 20; radius: 4
                                color: act ? mode2Root.studio.chipActiveBg : mode2Root.studio.chipBg
                                border.width: 1; border.color: act ? mode2Root.studio.chipActiveBorder : mode2Root.studio.lineCol
                                Text { id: btPidLbl; anchors.centerIn: parent; width: parent.width - 6; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: btPidChip.pid + " · " + String(btPidChip.modelData.name || ""); font.family: mode2Root.studio.uiFont; font.pixelSize: 10; color: btPidChip.act ? mode2Root.studio.chipActiveText : mode2Root.studio.textPrimary }
                                MouseArea {
                                    objectName: "batchQuickPartChip_" + btPidChip.index
                                    anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                                    onClicked: {
                                        mode2Root.studio.batchPartIdFromChip = true
                                        mode2Root.studio.batchPartId = btPidChip.selVal
                                    }
                                }
                            }
                        }
                    }
                    RowLayout {
                        visible: mode2Root.isBrassCrook(mode2Root.studio.subTargetInst)
                        Layout.fillWidth: true; spacing: 6
                        Rectangle {
                            Layout.fillWidth: true; height: 22; radius: 5
                            color: mode2Root.studio.subPreserveKeylessBrass ? mode2Root.studio.chipActiveBg : (btSubKbMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg)
                            border.width: 1; border.color: mode2Root.studio.subPreserveKeylessBrass ? mode2Root.studio.chipActiveBorder : mode2Root.studio.lineCol
                            Text {
                                anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight
                                text: (mode2Root.studio.subPreserveKeylessBrass ? "✓ " : "○ ") + (mode2Root.studio.tr("无调号铜管记谱", "Keyless Brass"))
                                font.family: mode2Root.studio.uiFont; font.pixelSize: 10; font.bold: mode2Root.studio.subPreserveKeylessBrass
                                color: mode2Root.studio.subPreserveKeylessBrass ? mode2Root.studio.chipActiveText : mode2Root.studio.textSecondary
                            }
                            MouseArea { id: btSubKbMa; objectName: "batchSubKeylessBrassToggle"; anchors.fill: parent; hoverEnabled: true; enabled: !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.subPreserveKeylessBrass = !mode2Root.studio.subPreserveKeylessBrass }
                        }
                    }
                    Text {
                        objectName: "batchSubSummaryLabel"
                        Layout.fillWidth: true; wrapMode: Text.WordWrap
                        readonly property bool effBrassKl: mode2Root.isBrassCrook(mode2Root.studio.subTargetInst) && mode2Root.studio.subPreserveKeylessBrass
                        text: mode2Root.studio.zh
                            ? ("目标乐器：" + mode2Root.crookDisplayName(mode2Root.studio.subTargetInst) + " (" + mode2Root.studio.subTargetInst + ")" + (effBrassKl ? " · 无调号铜管" : ""))
                            : ("Target instrument: " + mode2Root.crookDisplayName(mode2Root.studio.subTargetInst) + " (" + mode2Root.studio.subTargetInst + ")" + (effBrassKl ? " · Keyless Brass" : ""))
                        font.family: mode2Root.studio.uiFont; font.pixelSize: 10; color: mode2Root.studio.textSecondary
                    }
                }
                RowLayout {
                    visible: mode2Root.studio.batchTask === "errata_batch"
                    Layout.fillWidth: true; spacing: 6
                    Rectangle {
                        Layout.fillWidth: true; height: 28; radius: 5
                        color: pkRefMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text {
                            anchors.fill: parent; anchors.leftMargin: 8; anchors.rightMargin: 8
                            horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter; elide: Text.ElideMiddle
                            text: mode2Root.studio.batchReferencePath.length > 0
                                ? ((mode2Root.studio.tr("基准总谱：", "Ref: ")) + mode2Root.studio.batchReferencePath.split(/[\\/]/).pop())
                                : (mode2Root.studio.tr("选择基准总谱…", "Pick Reference Score…"))
                            font.family: mode2Root.studio.uiFont; font.pixelSize: 11; color: mode2Root.studio.textPrimary
                        }
                        MouseArea {
                            id: pkRefMa; objectName: "pickBatchRefBtn"; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                var fs = mode2Root.studio.controller.pickLocalFiles(mode2Root.studio.tr("选择批量勘误基准总谱", "Select Reference Full Score"), "MusicXML (*.musicxml *.xml *.mxl)")
                                if (fs.length > 0) mode2Root.studio.batchReferencePath = fs[0]
                            }
                        }
                    }
                    Rectangle {
                        visible: mode2Root.studio.batchReferencePath.length > 0
                        implicitWidth: clrRefLbl.implicitWidth + 14; height: 28; radius: 5
                        color: clrRefMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { id: clrRefLbl; anchors.centerIn: parent; text: mode2Root.studio.tr("改用画布", "Use Canvas"); font.family: mode2Root.studio.uiFont; font.pixelSize: 10; color: mode2Root.studio.textSecondary }
                        MouseArea { id: clrRefMa; objectName: "clearBatchRefBtn"; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: mode2Root.studio.batchReferencePath = "" }
                    }
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Rectangle {
                        Layout.fillWidth: true; height: 32; radius: 6
                        color: pkBatMa.containsMouse ? mode2Root.studio.chipHover : mode2Root.studio.chipBg; border.width: 1; border.color: mode2Root.studio.lineCol
                        Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.trFmt("选择多乐章 (%1)", "Pick Movements (%1)", [mode2Root.studio.batchFiles.length]); font.family: mode2Root.studio.uiFont; font.pixelSize: 12; color: mode2Root.studio.textPrimary }
                        MouseArea {
                            id: pkBatMa; objectName: "pickBatchFilesBtn"; anchors.fill: parent; enabled: !mode2Root.studio.controller.sidecarBusy; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                var fs = mode2Root.studio.controller.pickLocalFiles(mode2Root.studio.tr("选择多个乐章文件 (.musicxml / .mxl)", "Select Movement Files"), "MusicXML (*.musicxml *.xml *.mxl)")
                                if (fs.length > 0) mode2Root.studio.batchFiles = fs
                            }
                        }
                    }
                    Rectangle {
                        Layout.fillWidth: true; height: 32; radius: 6
                        opacity: mode2Root.studio.batchFiles.length > 0 && !mode2Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: goBatMa.containsMouse ? mode2Root.studio.accentHover : mode2Root.studio.accentCol
                        Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode2Root.studio.tr("批量处理并打包", "Run Batch ZIP"); font.family: mode2Root.studio.uiFont; font.pixelSize: 12; font.bold: true; color: "#FFFFFF" }
                        MouseArea {
                            id: goBatMa; objectName: "runBatchQueueBtn"; anchors.fill: parent; hoverEnabled: true
                            enabled: mode2Root.studio.batchFiles.length > 0 && !mode2Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                var subPid = String(mode2Root.studio.batchPartId || "").trim()
                                if (subPid.length === 0) {
                                    subPid = "id:P1"
                                    var plist = mode2Root.studio.controller.partsList
                                    if (plist && mode2Root.studio.subPartIndex >= 0 && mode2Root.studio.subPartIndex < plist.length) {
                                        subPid = mode2Root.quickPartSelector(plist[mode2Root.studio.subPartIndex], mode2Root.studio.subPartIndex)
                                    }
                                }
                                var effSubKl = mode2Root.isBrassCrook(mode2Root.studio.subTargetInst) && mode2Root.studio.subPreserveKeylessBrass
                                mode2Root.studio.controller.runBatchProcessQueue(mode2Root.studio.batchFiles, mode2Root.studio.batchTask, mode2Root.studio.batchTask === "standardize_order" ? mode2Root.studio.scoreOrderPreset : mode2Root.studio.layoutPreset, mode2Root.studio.subTargetInst, subPid, mode2Root.studio.batchReferencePath, mode2Root.studio.pitchModeKeylessBrass, effSubKl, mode2Root.studio.pageTurnStartOnVerso ? 2 : 1)
                            }
                        }
                    }
                }
                Text {
                    visible: mode2Root.studio.controller.batchQueueResult.total !== undefined
                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                    text: mode2Root.studio.zh
                        ? ("最近批处理：成功 " + Number(mode2Root.studio.controller.batchQueueResult.succeeded || 0) + "/" + Number(mode2Root.studio.controller.batchQueueResult.total || 0) + "（失败 " + Number(mode2Root.studio.controller.batchQueueResult.failed || 0) + "）")
                        : ("Last batch: " + Number(mode2Root.studio.controller.batchQueueResult.succeeded || 0) + "/" + Number(mode2Root.studio.controller.batchQueueResult.total || 0) + " ok (" + Number(mode2Root.studio.controller.batchQueueResult.failed || 0) + " failed)")
                    font.family: mode2Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode2Root.studio.okText
                }
            }
        }
    }
}
