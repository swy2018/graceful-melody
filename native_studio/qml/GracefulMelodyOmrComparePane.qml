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

Rectangle {
    id: omrComparePane
    required property var studio
    visible: omrComparePane.studio.controller.showOmrCompare
    color: omrComparePane.studio.panelBg

    ColumnLayout {
        anchors.fill: parent
        spacing: 0

        Rectangle {
            Layout.fillWidth: true
            height: 38
            color: omrComparePane.studio.cardBg
            border.width: 0

            Rectangle { anchors.bottom: parent.bottom; anchors.left: parent.left; anchors.right: parent.right; height: 1; color: omrComparePane.studio.lineCol }

            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: 10
                anchors.rightMargin: 8
                spacing: 4

                Text {
                    Layout.fillWidth: true
                    text: omrComparePane.studio.tr("原稿高清对照", "Scan Compare")
                    font.family: omrComparePane.studio.uiFont
                    font.pixelSize: 13
                    font.bold: true
                    color: omrComparePane.studio.textPrimary
                    elide: Text.ElideRight
                }

                // Multi-page switcher when > 1 page loaded!
                RowLayout {
                    visible: omrComparePane.studio.controller.omrComparePages.length > 1
                    spacing: 3
                    Rectangle {
                        implicitWidth: 24; implicitHeight: 24; height: 24; radius: 4
                        opacity: omrComparePane.studio.controller.omrComparePageIndex > 0 ? 1.0 : 0.4
                        color: omrComparePane.studio.chipBg; border.width: 1; border.color: omrComparePane.studio.lineCol
                        Text { anchors.centerIn: parent; text: "‹"; font.pixelSize: 14; font.bold: true; color: omrComparePane.studio.textPrimary }
                        MouseArea { objectName: "prevScan"; anchors.fill: parent; enabled: omrComparePane.studio.controller.omrComparePageIndex > 0; cursorShape: Qt.PointingHandCursor; onClicked: { proofreader.clearPendingAdvance(); proofreader.locatedCheck = null; proofreader.locatedPage = -1; omrComparePane.studio.controller.setOmrComparePage(omrComparePane.studio.controller.omrComparePageIndex - 1) } }
                    }
                    Text {
                        text: (omrComparePane.studio.controller.omrComparePageIndex + 1) + "/" + omrComparePane.studio.controller.omrComparePages.length
                        font.family: omrComparePane.studio.uiFont; font.pixelSize: 12; font.bold: true; color: omrComparePane.studio.textPrimary
                    }
                    Rectangle {
                        implicitWidth: 24; implicitHeight: 24; height: 24; radius: 4
                        opacity: omrComparePane.studio.controller.omrComparePageIndex + 1 < omrComparePane.studio.controller.omrComparePages.length ? 1.0 : 0.4
                        color: omrComparePane.studio.chipBg; border.width: 1; border.color: omrComparePane.studio.lineCol
                        Text { anchors.centerIn: parent; text: "›"; font.pixelSize: 14; font.bold: true; color: omrComparePane.studio.textPrimary }
                        MouseArea { objectName: "nextScan"; anchors.fill: parent; enabled: omrComparePane.studio.controller.omrComparePageIndex + 1 < omrComparePane.studio.controller.omrComparePages.length; cursorShape: Qt.PointingHandCursor; onClicked: { proofreader.clearPendingAdvance(); proofreader.locatedCheck = null; proofreader.locatedPage = -1; omrComparePane.studio.controller.setOmrComparePage(omrComparePane.studio.controller.omrComparePageIndex + 1) } }
                    }
                }

                Rectangle {
                    implicitWidth: 24; height: 24; radius: 4
                    color: zmOutMa.containsMouse ? omrComparePane.studio.chipHover : omrComparePane.studio.chipBg; border.width: 1; border.color: omrComparePane.studio.lineCol
                    Text { anchors.centerIn: parent; text: "−"; font.pixelSize: 14; font.bold: true; color: omrComparePane.studio.textPrimary }
                    MouseArea { id: zmOutMa; objectName: "zmOutMa"; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: omrComparePane.studio.scanZoom = Math.max(0.4, omrComparePane.studio.scanZoom - 0.15) }
                }
                Rectangle {
                    implicitWidth: 44; height: 24; radius: 4
                    color: zmRstMa.containsMouse ? omrComparePane.studio.chipHover : omrComparePane.studio.fieldBg; border.width: 1; border.color: omrComparePane.studio.lineCol
                    Text {
                        anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight
                        text: Math.round(omrComparePane.studio.scanZoom * 100) + "%"
                        font.family: omrComparePane.studio.uiFont; font.pixelSize: 11; font.bold: true; color: omrComparePane.studio.textPrimary
                    }
                    MouseArea {
                        id: zmRstMa; objectName: "zmRstMa"; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                        onClicked: { omrComparePane.studio.scanZoom = 1.0; omrComparePane.studio.scanRotation = 0 }
                    }
                    QQC.ToolTip.visible: zmRstMa.containsMouse
                    QQC.ToolTip.delay: 350
                    QQC.ToolTip.text: omrComparePane.studio.tr("点击重置 100% 缩放与旋转", "Reset 100% zoom & rotation")
                }
                Rectangle {
                    implicitWidth: 24; height: 24; radius: 4
                    color: zmInMa.containsMouse ? omrComparePane.studio.chipHover : omrComparePane.studio.chipBg; border.width: 1; border.color: omrComparePane.studio.lineCol
                    Text { anchors.centerIn: parent; text: "+"; font.pixelSize: 14; font.bold: true; color: omrComparePane.studio.textPrimary }
                    MouseArea { id: zmInMa; objectName: "zmInMa"; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: omrComparePane.studio.scanZoom = Math.min(3.0, omrComparePane.studio.scanZoom + 0.15) }
                }
                Rectangle {
                    implicitWidth: 26; height: 24; radius: 4
                    color: rotMa.containsMouse ? omrComparePane.studio.chipHover : omrComparePane.studio.chipBg; border.width: 1; border.color: omrComparePane.studio.lineCol
                    Text { anchors.centerIn: parent; text: "↻"; font.pixelSize: 13; font.bold: true; color: omrComparePane.studio.textPrimary }
                    MouseArea {
                        id: rotMa; objectName: "rotMa"; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                        onClicked: omrComparePane.studio.scanRotation = (omrComparePane.studio.scanRotation + 90) % 360
                    }
                    QQC.ToolTip.visible: rotMa.containsMouse
                    QQC.ToolTip.delay: 350
                    QQC.ToolTip.text: omrComparePane.studio.tr("顺时针旋转 90°（手机横拍原稿）", "Rotate 90° clockwise")
                }
                Rectangle {
                    implicitWidth: 44; height: 24; radius: 4
                    color: hideScMa.containsMouse ? omrComparePane.studio.chipHover : omrComparePane.studio.chipBg; border.width: 1; border.color: omrComparePane.studio.lineCol
                    Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: omrComparePane.studio.tr("收起", "Hide"); font.family: omrComparePane.studio.uiFont; font.pixelSize: 12; color: omrComparePane.studio.textPrimary }
                    MouseArea { id: hideScMa; objectName: "hideScMa"; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: omrComparePane.studio.controller.showOmrCompare = false }
                }
            }
        }

        ColumnLayout {
            id: proofreaderBar
            Layout.fillWidth: true
            Layout.leftMargin: 6
            Layout.rightMargin: 6
            spacing: 4
            visible: omrComparePane.studio.controller.hasScore && omrComparePane.studio.controller.scanChecks.length > 0
            RowLayout {
                id: proofreader
                Layout.fillWidth: true
                spacing: 4
                enabled: omrComparePane.studio.controller.originalBars === omrComparePane.studio.controller.measureCount && !omrComparePane.studio.controller.isNoteInput
            property int position: -1
            property var locatedCheck: null
            property int locatedPage: -1
            property int advanceAfterConfirmIdx: -1
            property var advanceAfterConfirmCheck: null
            property int advanceAfterConfirmCount: 0
            property bool wasSidecarBusy: false
            property string lastChecksSig: ""
            readonly property var checks: omrComparePane.studio.controller.scanChecks
            readonly property string scoreFile: omrComparePane.studio.controller.lastOmrOutputPath
            readonly property int notationToken: omrComparePane.studio.controller.notationViewToken
            function clearPendingAdvance() {
                advanceAfterConfirmIdx = -1
                advanceAfterConfirmCheck = null
                advanceAfterConfirmCount = 0
            }
            function countMatchingChecks(list, target) {
                if (!list || !target) return 0
                var cnt = 0
                for (var i = 0; i < list.length; ++i) {
                    if (sameCheck(list[i], target)) cnt++
                }
                return cnt
            }
            onNotationTokenChanged: {
                // O01/O04: Part-tab switch or actual notation reload invalidates prior canvas location,
                // while Save / Save As (undo stackChanged) preserves active proofreading position!
                position = -1
                locatedCheck = null
                locatedPage = -1
                if (!omrComparePane.studio.controller.sidecarBusy) {
                    clearPendingAdvance()
                }
                unavailable = false
            }
            function pinKey(c) {
                if (!c || !c.pin) return null
                return [Number(c.pin.page || 0), Number(c.pin.x || 0), Number(c.pin.y || 0)]
            }
            function sameCheck(a, b) {
                if (!a || !b) return false
                const pa = pinKey(a), pb = pinKey(b)
                const samePin = (pa === null && pb === null)
                    || (pa !== null && pb !== null && pa[0] === pb[0] && pa[1] === pb[1] && pa[2] === pb[2])
                return Number(a.bar || 0) === Number(b.bar || 0)
                    && String(a.kind || "") === String(b.kind || "")
                    && Number(a.part_index || 0) === Number(b.part_index || 0)
                    && String(a.voice || "") === String(b.voice || "")
                    && String(a.detail || "") === String(b.detail || "")
                    && String(a.marker || "") === String(b.marker || "")
                    && samePin
            }
            function checksSignature(list) {
                if (!list || !list.length) return ""
                var out = []
                for (var i = 0; i < list.length; ++i) {
                    var c = list[i] || {}
                    out.push([
                        Number(c.bar || 0),
                        String(c.kind || ""),
                        Number(c.part_index || 0),
                        String(c.voice || ""),
                        String(c.detail || ""),
                        String(c.marker || ""),
                        pinKey(c)
                    ])
                }
                return JSON.stringify(out)
            }
            function activeLocatedPin() {
                const c = locatedCheck
                if (!c || c.kind !== "uncertain" || !c.pin) return null
                if (Number(c.pin.page || 0) !== omrComparePane.studio.controller.omrComparePageIndex) return null
                return c.pin
            }
            function centerOnPin(pin) {
                if (!pin || scanImg.width <= 0 || scanImg.height <= 0) return false
                // Codex P05: Use mapToItem across 0°/90°/180°/270° rotation & zoom cleanly!
                const pt = scanImg.mapToItem(scanBox, Number(pin.x || 0) * scanImg.width, Number(pin.y || 0) * scanImg.height)
                const maxX = Math.max(0, scanFlick.contentWidth - scanFlick.width)
                const maxY = Math.max(0, scanFlick.contentHeight - scanFlick.height)
                scanFlick.contentX = Math.max(0, Math.min(maxX, scanBox.x + pt.x - scanFlick.width / 2))
                scanFlick.contentY = Math.max(0, Math.min(maxY, scanBox.y + pt.y - scanFlick.height / 2))
                return true
            }
            onScoreFileChanged: {
                if (scoreFile.length === 0) {
                    position = -1
                    locatedCheck = null
                    locatedPage = -1
                }
                clearPendingAdvance()
                unavailable = false
            }
            onChecksChanged: {
                const sig = checksSignature(checks)
                if (sig === lastChecksSig) return
                lastChecksSig = sig
                const pendingIdx = advanceAfterConfirmIdx
                const pendingChk = advanceAfterConfirmCheck
                const pendingPreCount = advanceAfterConfirmCount
                clearPendingAdvance()
                if (pendingIdx >= 0 && pendingChk !== null && checks.length > 0 && enabled) {
                    const postCount = countMatchingChecks(checks, pendingChk)
                    if (postCount < pendingPreCount) {
                        goTo(Math.min(pendingIdx, checks.length - 1))
                        return
                    }
                }
                if (locatedCheck !== null) {
                    var found = -1
                    for (var i = 0; i < checks.length; ++i) {
                        if (sameCheck(checks[i], locatedCheck)) { found = i; break }
                    }
                    if (found >= 0) {
                        position = found
                        goTo(found)
                        return
                    }
                    position = -1
                    locatedCheck = null
                    locatedPage = -1
                    unavailable = false
                } else {
                    if (position >= checks.length) position = -1
                    unavailable = false
                }
            }
            Connections {
                target: omrComparePane.studio.controller
                function onSidecarStateChanged() {
                    const busy = Boolean(omrComparePane.studio.controller.sidecarBusy)
                    if (proofreader.wasSidecarBusy && !busy && proofreader.advanceAfterConfirmIdx >= 0) {
                        // Sidecar finished without triggering a removal in onChecksChanged (e.g. error/abort): clear stale arm.
                        proofreader.clearPendingAdvance()
                    }
                    proofreader.wasSidecarBusy = busy
                }
            }
            property bool unavailable: false
            function label(c) {
                const kind = c.kind === "slur" ? (omrComparePane.studio.tr("连线", "Slur"))
                    : c.kind === "uncertain" ? (c.detail ? omrComparePane.studio.trFmt("模糊记号 (%1)", "Uncertain (%1)", [c.detail]) : omrComparePane.studio.tr("模糊记号", "Uncertain"))
                    : c.kind === "disagreement" ? (omrComparePane.studio.tr("双引擎分歧", "Engine difference"))
                    : c.kind === "measure_duration_mismatch" ? (omrComparePane.studio.tr("时值", "Duration"))
                    : c.kind === "rhythm" ? (omrComparePane.studio.tr("节奏", "Rhythm"))
                    : c.kind === "octave" ? (omrComparePane.studio.tr("八度", "Octave"))
                    : c.kind === "repeat" ? (omrComparePane.studio.tr("反复", "Repeat"))
                    : c.kind === "reread" ? (omrComparePane.studio.tr("复读结果", "Second reading"))
                    : (omrComparePane.studio.tr("核对", "Review"))
                const bar = c.number || c.bar
                return omrComparePane.studio.trFmt("第 %1 小节", "Bar %1", [bar]) + " · " + kind
                    + (c.part_name ? " · " + c.part_name : "")
                    + (c.voice ? (omrComparePane.studio.tr(" · 声部 ", " · Voice ")) + c.voice : "")
            }
            function goTo(next) {
                clearPendingAdvance()
                if (!enabled || next < 0 || next >= checks.length) {
                    locatedCheck = null
                    locatedPage = -1
                    if (position >= checks.length) position = -1
                    return
                }
                unavailable = !omrComparePane.studio.controller.locateScanCheck(next, omrComparePane.studio.paintView.width, omrComparePane.studio.paintView.height)
                if (!unavailable) {
                    position = next
                    locatedCheck = checks[next]
                    locatedPage = omrComparePane.studio.controller.omrComparePageIndex
                    const pin = activeLocatedPin()
                    if (pin) {
                        Qt.callLater(function() {
                            const curPin = proofreader.activeLocatedPin()
                            if (curPin) proofreader.centerOnPin(curPin)
                        })
                        centerOnPin(pin)
                    }
                } else {
                    locatedCheck = null
                    locatedPage = -1
                    if (position >= checks.length) position = -1
                }
            }
            function move(delta) {
                const count = checks.length
                if (!count) return
                const next = position < 0 ? (delta > 0 ? 0 : count - 1) : (position + count + delta) % count
                goTo(next)
            }
            QQC.Button {
                objectName: "previousCheck"
                text: "‹"
                Layout.preferredWidth: 34
                Accessible.name: omrComparePane.studio.tr("上一处待核对", "Previous check")
                onClicked: proofreader.move(-1)
            }
            QQC.ComboBox {
                id: checkPicker
                objectName: "checkPicker"
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                Layout.preferredWidth: 160
                font.family: omrComparePane.studio.uiFont
                font.pixelSize: 12
                model: proofreader.checks.map(c => proofreader.label(c))
                currentIndex: proofreader.position
                Accessible.name: omrComparePane.studio.tr("选择待核对小节", "Select a review location")
                displayText: {
                    if (omrComparePane.studio.controller.originalBars !== omrComparePane.studio.controller.measureCount)
                        return omrComparePane.studio.tr("小节数已变，定位暂停", "Bar count changed")
                    if (omrComparePane.studio.controller.isNoteInput)
                        return omrComparePane.studio.tr("退出音符输入后定位", "Exit note input")
                    if (proofreader.unavailable)
                        return omrComparePane.studio.tr("无法定位，请核对原谱", "Location unavailable")
                    const n = proofreader.position
                    if (n < 0) return omrComparePane.studio.trFmt("待核对 %1 处", "%1 checks", [count])
                    return (n + 1) + "/" + count + "  " + textAt(n)
                }
                onActivated: function(index) { proofreader.goTo(index) }
                QQC.ToolTip.visible: hovered && !popup.visible
                QQC.ToolTip.delay: 400
                QQC.ToolTip.text: displayText
            }
                QQC.Button {
                    objectName: "nextCheck"
                    property int checkPosition: proofreader.position
                    text: "›"
                    Layout.preferredWidth: 34
                    Accessible.name: omrComparePane.studio.tr("下一处待核对", "Next check")
                    onClicked: proofreader.move(1)
                }
                QQC.Button {
                    objectName: "dismissCheck"
                    readonly property bool isSelectedUncertain: proofreader.position >= 0
                        && proofreader.position < proofreader.checks.length
                        && String((proofreader.checks[proofreader.position] || {}).kind || "").toLowerCase() === "uncertain"
                    // O01/O05: Bind dismiss strictly to a verified, currently located non-uncertain check on the SAME displayed compare page!
                    enabled: proofreader.position >= 0 && proofreader.position < proofreader.checks.length
                        && proofreader.locatedCheck !== null
                        && proofreader.locatedPage === omrComparePane.studio.controller.omrComparePageIndex
                        && proofreader.sameCheck(proofreader.checks[proofreader.position], proofreader.locatedCheck)
                        && !proofreader.unavailable
                        && !isSelectedUncertain && !omrComparePane.studio.controller.sidecarBusy
                    text: "✓"
                    Layout.preferredWidth: 34
                    Accessible.name: omrComparePane.studio.tr("标为已核对", "Mark check reviewed")
                    QQC.ToolTip.visible: hovered
                    QQC.ToolTip.delay: 350
                    QQC.ToolTip.text: isSelectedUncertain
                        ? (omrComparePane.studio.tr("存疑记号请使用右侧「清除存疑」确认并写入乐谱", "Use 'Clear ?' to confirm and clear uncertain marks"))
                        : (omrComparePane.studio.tr("标为已核对并跳至下一处", "Mark reviewed & advance to next check"))
                    onClicked: {
                        const idx = proofreader.position
                        const prevLocated = proofreader.locatedCheck
                        const prevPage = proofreader.locatedPage
                        proofreader.clearPendingAdvance()
                        proofreader.locatedCheck = null
                        proofreader.locatedPage = -1
                        if (omrComparePane.studio.controller.dismissScanCheck(idx)) {
                            if (proofreader.checks.length > 0) {
                                proofreader.goTo(Math.min(idx, proofreader.checks.length - 1))
                            } else {
                                proofreader.position = -1
                                proofreader.unavailable = false
                            }
                        } else {
                            proofreader.locatedCheck = prevLocated
                            proofreader.locatedPage = prevPage
                        }
                    }
                }
            }
            Flow {
                id: uncertainActionRow
                objectName: "uncertainActionRow"
                Layout.fillWidth: true
                spacing: 4
                visible: confirmSingleUncertainBtn.visible || stripOmrUncertainBtn.visible
                QQC.Button {
                    id: confirmSingleUncertainBtn
                    objectName: "confirmSingleUncertainBtn"
                    readonly property bool isLocatedUncertain: proofreader.position >= 0
                        && proofreader.position < proofreader.checks.length
                        && proofreader.locatedCheck !== null
                        && proofreader.locatedPage === omrComparePane.studio.controller.omrComparePageIndex
                        && proofreader.sameCheck(proofreader.checks[proofreader.position], proofreader.locatedCheck)
                        && !proofreader.unavailable
                        && String((proofreader.checks[proofreader.position] || {}).kind || "").toLowerCase() === "uncertain"
                    visible: isLocatedUncertain
                    enabled: isLocatedUncertain && proofreader.enabled && !omrComparePane.studio.controller.sidecarBusy && !omrComparePane.studio.controller.isNoteInput
                    text: omrComparePane.studio.tr("✓ 确认此锚点", "✓ Confirm Pin")
                    Accessible.name: omrComparePane.studio.tr("确认并单独清除当前存疑锚点", "Confirm and strip only this uncertain pin")
                    QQC.ToolTip.visible: hovered
                    QQC.ToolTip.delay: 350
                    QQC.ToolTip.text: omrComparePane.studio.tr("清除当前这一处存疑标记并跳至下一处", "Confirm and clear this uncertain mark, then advance")
                    onClicked: {
                        const inPlace = !omrComparePane.studio.controller.preferSaveAsCopy
                        if (inPlace) {
                            proofreader.advanceAfterConfirmIdx = proofreader.position
                            proofreader.advanceAfterConfirmCheck = proofreader.locatedCheck
                            proofreader.advanceAfterConfirmCount = proofreader.countMatchingChecks(proofreader.checks, proofreader.locatedCheck)
                        } else {
                            proofreader.clearPendingAdvance()
                        }
                        omrComparePane.studio.controller.runStripSingleOmrUncertainOnCurrent(proofreader.position, inPlace)
                        if (inPlace && !omrComparePane.studio.controller.sidecarBusy) {
                            // Synchronous rejection/no-op that never entered sidecarBusy: clear stale arm immediately.
                            proofreader.clearPendingAdvance()
                        }
                    }
                }
                QQC.Button {
                    id: stripOmrUncertainBtn
                    objectName: "stripOmrUncertainBtn"
                    readonly property int uncertainCount: {
                        const list = proofreader.checks || []
                        var cnt = 0
                        for (var i = 0; i < list.length; ++i) {
                            if (list[i] && list[i].kind === "uncertain") cnt++
                        }
                        return cnt
                    }
                    readonly property bool hasUncertain: uncertainCount > 0
                    visible: hasUncertain
                    enabled: !omrComparePane.studio.controller.sidecarBusy && !omrComparePane.studio.controller.isNoteInput
                    text: uncertainCount > 1
                        ? omrComparePane.studio.trFmt("清除全部 (%1)", "Clear All (%1)", [uncertainCount])
                        : (omrComparePane.studio.tr("清除存疑", "Clear ?"))
                    Accessible.name: omrComparePane.studio.tr("确认并清除全部 OMR 存疑标记", "Confirm and strip all OMR uncertain markers")
                    QQC.ToolTip.visible: hovered
                    QQC.ToolTip.delay: 350
                    QQC.ToolTip.text: omrComparePane.studio.tr("核对完成后清除乐谱中全部存疑标记", "Clear all reviewed uncertain marks from the score")
                    onClicked: {
                        proofreader.clearPendingAdvance()
                        omrComparePane.studio.controller.runStripOmrUncertainOnCurrent(!omrComparePane.studio.controller.preferSaveAsCopy)
                    }
                }
            }
        }

        // v0.8.0 OMR Measure Confidence Heatmap Strip (Green / Amber / Vermilion, click-to-jump + bounded inline inspector)
        Rectangle {
            id: heatmapStrip
            objectName: "omrConfidenceHeatmap"
            visible: omrComparePane.studio.controller.hasScore && omrComparePane.studio.controller.omrMeasureConfidence.length > 0
            Layout.fillWidth: true
            implicitHeight: hmCol.implicitHeight + 12
            color: omrComparePane.studio.cardBg
            property int hoveredIdx: -1
            readonly property int activePos: Number((omrComparePane.studio.controller.activeScanHighlight || ({})).bar_position || 0)
            function entryBarPos(entry, idx, list) {
                if (!entry) return idx + 1
                if (entry.bar_position !== undefined && Number(entry.bar_position) > 0)
                    return Number(entry.bar_position)
                // B28: Full legacy per-bar list (same length as score measures, e.g. [9, 10] or repeated [1, 2, 1, 2]) maps 1-to-1 by physical index!
                const mCount = Number(omrComparePane.studio.controller.measureCount || 0)
                if (list && mCount > 0 && list.length === mCount)
                    return idx + 1
                const hasPickup0 = list && list.length > 0 && String(list[0].measure !== undefined ? list[0].measure : "").trim() === "0"
                const raw = entry.measure !== undefined ? String(entry.measure).trim() : ""
                if (/^\d+$/.test(raw)) {
                    const bn = parseInt(raw, 10)
                    return hasPickup0 ? (bn + 1) : (bn > 0 ? bn : (idx + 1))
                }
                return idx + 1
            }
            readonly property var detailEntry: {
                const list = omrComparePane.studio.controller.omrMeasureConfidence || []
                if (hoveredIdx >= 0 && hoveredIdx < list.length) return list[hoveredIdx]
                if (activePos >= 1) {
                    for (var i = 0; i < list.length; ++i) {
                        if (entryBarPos(list[i], i, list) === activePos) return list[i]
                    }
                }
                return list.length > 0 ? list[0] : null
            }

            Rectangle { anchors.bottom: parent.bottom; anchors.left: parent.left; anchors.right: parent.right; height: 1; color: omrComparePane.studio.lineCol }

            ColumnLayout {
                id: hmCol
                anchors.fill: parent
                anchors.margins: 6
                spacing: 5

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 6
                    Text {
                        Layout.fillWidth: true
                        text: omrComparePane.studio.controller.omrOverallConfidence >= 0
                              ? omrComparePane.studio.trFmt("小节置信度热力图 · 总体 %1%", "Confidence Heatmap · Overall %1%", [Math.round(omrComparePane.studio.controller.omrOverallConfidence * 100)])
                              : (omrComparePane.studio.tr("小节置信度热力图", "Measure Confidence Heatmap"))
                        font.family: omrComparePane.studio.uiFont; font.pixelSize: 11; font.bold: true
                        color: omrComparePane.studio.textPrimary
                        elide: Text.ElideRight
                    }
                    RowLayout {
                        spacing: 5
                        Rectangle { width: 8; height: 8; radius: 4; color: omrComparePane.studio.okText }
                        Text { text: omrComparePane.studio.tr("高", "Hi"); font.family: omrComparePane.studio.uiFont; font.pixelSize: 10; color: omrComparePane.studio.textSecondary }
                        Rectangle { width: 8; height: 8; radius: 4; color: omrComparePane.studio.warnText }
                        Text { text: omrComparePane.studio.tr("中", "Mid"); font.family: omrComparePane.studio.uiFont; font.pixelSize: 10; color: omrComparePane.studio.textSecondary }
                        Rectangle { width: 8; height: 8; radius: 4; color: omrComparePane.studio.accentCol }
                        Text { text: omrComparePane.studio.tr("复核", "Low"); font.family: omrComparePane.studio.uiFont; font.pixelSize: 10; color: omrComparePane.studio.textSecondary }
                    }
                }

                Flickable {
                    Layout.fillWidth: true
                    Layout.preferredHeight: Math.min(82, hmFlow.implicitHeight)
                    Layout.maximumHeight: 82
                    contentWidth: width
                    contentHeight: hmFlow.implicitHeight
                    clip: true
                    boundsBehavior: Flickable.StopAtBounds
                    QQC.ScrollBar.vertical: QQC.ScrollBar { policy: QQC.ScrollBar.AsNeeded }

                    Flow {
                        id: hmFlow
                        width: parent.width
                        spacing: 4

                        Repeater {
                            model: omrComparePane.studio.controller.omrMeasureConfidence
                            delegate: Rectangle {
                                id: hmCell
                                required property int index
                                required property var modelData
                                readonly property string lvl: String(modelData.level || "yellow")
                                readonly property string rawBar: modelData.measure !== undefined ? String(modelData.measure).trim() : ""
                                readonly property bool validBar: /^\d+$/.test(rawBar)
                                readonly property int barNo: validBar ? parseInt(rawBar, 10) : (index + 1)
                                readonly property int barPos: heatmapStrip.entryBarPos(modelData, index, omrComparePane.studio.controller.omrMeasureConfidence || [])
                                readonly property bool isActiveChip: heatmapStrip.activePos === barPos
                                readonly property bool canJump: !omrComparePane.studio.controller.isNoteInput && barPos >= 1 && barPos <= omrComparePane.studio.controller.measureCount
                                    && (omrComparePane.studio.controller.originalBars <= 0 || omrComparePane.studio.controller.originalBars === omrComparePane.studio.controller.measureCount)
                                readonly property int pct: Math.round(Number(modelData.score || 0) * 100)
                                implicitWidth: hmLbl.implicitWidth + 10
                                height: 22; radius: 4
                                opacity: canJump ? 1.0 : 0.55
                                color: lvl === "green" ? omrComparePane.studio.okBg : (lvl === "red" ? omrComparePane.studio.chipActiveBg : omrComparePane.studio.warnBg)
                                border.width: isActiveChip ? 2 : 1
                                border.color: isActiveChip ? omrComparePane.studio.accentCol
                                    : (lvl === "green" ? omrComparePane.studio.okBorder : (lvl === "red" ? omrComparePane.studio.chipActiveBorder : omrComparePane.studio.warnBorder))
                                scale: hmMa.pressed && canJump ? 0.94 : 1.0
                                Behavior on scale { NumberAnimation { duration: 90; easing.type: Easing.OutCubic } }

                                Text {
                                    id: hmLbl
                                    anchors.centerIn: parent
                                    text: (hmCell.barNo <= 0 ? (omrComparePane.studio.tr("弱起", "Pickup")) : ("m." + hmCell.barNo))
                                        + (hmCell.modelData.voice && String(hmCell.modelData.voice) !== "1" ? ("v" + hmCell.modelData.voice) : "")
                                    font.family: omrComparePane.studio.uiFont; font.pixelSize: 11; font.bold: hmCell.lvl === "red" || hmCell.isActiveChip
                                    color: hmCell.lvl === "green" ? omrComparePane.studio.okText : (hmCell.lvl === "red" ? omrComparePane.studio.chipActiveText : omrComparePane.studio.warnText)
                                }
                                MouseArea {
                                    id: hmMa
                                    objectName: "heatmap_" + hmCell.index
                                    anchors.fill: parent
                                    enabled: hmCell.canJump
                                    hoverEnabled: true
                                    cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                                    onEntered: heatmapStrip.hoveredIdx = hmCell.index
                                    onExited: if (heatmapStrip.hoveredIdx === hmCell.index) heatmapStrip.hoveredIdx = -1
                                    onClicked: {
                                        proofreader.clearPendingAdvance()
                                        proofreader.locatedCheck = null
                                        proofreader.locatedPage = -1
                                        omrComparePane.studio.controller.jumpToMeasure(hmCell.barPos, 0, true)
                                        omrComparePane.studio.releaseEditorFocus()
                                    }
                                }
                            }
                        }
                    }
                }

                // Bounded inline detail bar (never overflows outside omrComparePane or occludes left rail!)
                Rectangle {
                    id: hmDetailBar
                    objectName: "omrHeatmapDetailBar"
                    visible: heatmapStrip.detailEntry !== null
                    Layout.fillWidth: true
                    implicitHeight: hmDetailTxt.implicitHeight + 8
                    radius: 5
                    color: omrComparePane.studio.fieldBg
                    border.width: 1
                    border.color: omrComparePane.studio.lineCol

                    Text {
                        id: hmDetailTxt
                        anchors.fill: parent
                        anchors.margins: 4
                        wrapMode: Text.WordWrap
                        font.family: omrComparePane.studio.uiFont; font.pixelSize: 11
                        color: omrComparePane.studio.textSecondary
                        text: {
                            const e = heatmapStrip.detailEntry
                            if (!e) return ""
                            const raw = e.measure !== undefined ? String(e.measure).trim() : ""
                            const bNo = /^\d+$/.test(raw) ? parseInt(raw, 10) : Math.max(1, heatmapStrip.activePos)
                            const pct = Math.round(Number(e.score || 0) * 100)
                            const head = bNo <= 0
                                ? omrComparePane.studio.trFmt("弱起小节 · 置信度 %1%", "Pickup bar · %1%", [pct])
                                : omrComparePane.studio.trFmt("第 %1 小节 · 置信度 %2%", "Bar %1 · %2%", [bNo, pct])
                            return head + (e.reason ? (" — " + String(e.reason)) : "")
                        }
                    }
                }
            }
        }

        Flickable {
            id: scanFlick
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            contentWidth: Math.max(width, scanBox.width + 16)
            contentHeight: Math.max(height, scanBox.height + 16)
            QQC.ScrollBar.vertical: QQC.ScrollBar { policy: QQC.ScrollBar.AsNeeded }
            QQC.ScrollBar.horizontal: QQC.ScrollBar { policy: QQC.ScrollBar.AsNeeded }

            Item {
                id: scanBox
                readonly property bool swapped: (omrComparePane.studio.scanRotation % 180) !== 0
                width: swapped ? scanImg.height : scanImg.width
                height: swapped ? scanImg.width : scanImg.height
                x: Math.max(8, (scanFlick.width - width) / 2)
                y: 8

                Image {
                    id: scanImg
                    anchors.centerIn: parent
                    source: omrComparePane.studio.controller.omrPreviewImagePath
                    width: Math.max(200, (omrComparePane.width - 24) * omrComparePane.studio.scanZoom)
                    height: sourceSize.width > 0 ? Math.round(width * (sourceSize.height / sourceSize.width)) : Math.round(width * 1.414)
                    fillMode: Image.PreserveAspectFit
                    smooth: true
                    rotation: omrComparePane.studio.scanRotation

                    // v0.9.0 OMR Scan Vermilion Measure BBox Linkage Highlight
                    Rectangle {
                        id: scanMeasureBbox
                        objectName: "scanMeasureBbox"
                        readonly property var hl: omrComparePane.studio.controller.activeScanHighlight || ({})
                        visible: omrComparePane.studio.controller.showOmrCompare && Boolean(hl.valid) && Number(hl.page || 0) === omrComparePane.studio.controller.omrComparePageIndex
                        x: Math.round(Number(hl.x || 0) * scanImg.width)
                        y: Math.round(Number(hl.y || 0) * scanImg.height)
                        width: Math.max(18, Math.round(Number(hl.width || 0) * scanImg.width))
                        height: Math.max(18, Math.round(Number(hl.height || 0) * scanImg.height))
                        radius: 4
                        color: "#22C4281C"
                        border.width: 2.5
                        border.color: "#C4281C"
                        Behavior on x { NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }
                        Behavior on y { NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }
                        Behavior on width { NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }
                        Behavior on height { NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }

                        Rectangle {
                            anchors.left: parent.left
                            anchors.bottom: parent.top
                            anchors.bottomMargin: 2
                            implicitWidth: bboxBadgeTxt.implicitWidth + 8
                            height: 16
                            radius: 3
                            color: "#C4281C"
                            Text {
                                id: bboxBadgeTxt
                                anchors.centerIn: parent
                                text: Number(scanMeasureBbox.hl.measure || 0) <= 0
                                    ? (omrComparePane.studio.tr("弱起", "Pickup"))
                                    : ("m." + Number(scanMeasureBbox.hl.measure || 1))
                                font.family: omrComparePane.studio.uiFont; font.pixelSize: 10; font.bold: true; color: "#FFFFFF"
                            }
                        }
                    }

                    // v1.0.0-beta11 Stage 3.9 Pixel-Grounded Note-Level Uncertainty Pins (click to jump!)
                    Repeater {
                        model: omrComparePane.studio.controller.scanChecks
                        delegate: Item {
                            id: uncPin
                            required property int index
                            required property var modelData
                            readonly property var pinObj: (modelData && modelData.kind === "uncertain" && modelData.pin) ? modelData.pin : null
                            readonly property bool isActivePin: proofreader.position === index
                            visible: omrComparePane.studio.controller.showOmrCompare
                                && pinObj !== null
                                && Number(pinObj.page || 0) === omrComparePane.studio.controller.omrComparePageIndex
                                && scanImg.width > 0 && scanImg.height > 0
                            x: pinObj ? Math.round(Number(pinObj.x || 0) * scanImg.width) - 10 : 0
                            y: pinObj ? Math.round(Number(pinObj.y || 0) * scanImg.height) - 10 : 0
                            width: 20
                            height: 20
                            z: isActivePin ? 4 : 2

                            Rectangle {
                                anchors.centerIn: parent
                                width: uncPin.isActivePin ? 18 : 14
                                height: uncPin.isActivePin ? 18 : 14
                                radius: width / 2
                                color: uncPin.isActivePin ? "#55C4281C" : "#44D97706"
                                border.width: uncPin.isActivePin ? 2.5 : 1.8
                                border.color: uncPin.isActivePin ? "#C4281C" : "#D97706"
                                Behavior on width { NumberAnimation { duration: 120; easing.type: Easing.OutCubic } }
                                Behavior on height { NumberAnimation { duration: 120; easing.type: Easing.OutCubic } }
                                Rectangle {
                                    anchors.centerIn: parent
                                    width: 4; height: 4; radius: 2
                                    color: uncPin.isActivePin ? "#C4281C" : "#B45309"
                                }
                            }
                            MouseArea {
                                id: pinMa
                                objectName: "omrUncertainPin_" + uncPin.index
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: proofreader.enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                                onClicked: {
                                    if (proofreader.enabled) {
                                        proofreader.goTo(uncPin.index)
                                        omrComparePane.studio.releaseEditorFocus()
                                    }
                                }
                            }
                            QQC.ToolTip {
                                visible: pinMa.containsMouse
                                delay: 250
                                contentItem: Text {
                                    text: proofreader.label(uncPin.modelData)
                                    textFormat: Text.PlainText
                                    font.family: omrComparePane.studio.uiFont
                                    font.pixelSize: 11
                                    color: omrComparePane.studio.textPrimary
                                }
                            }
                        }
                    }
                }
            }

            Connections {
                target: omrComparePane.studio
                function onScanZoomChanged() {
                    const pin = proofreader.activeLocatedPin()
                    if (pin) Qt.callLater(function() { const p = proofreader.activeLocatedPin(); if (p) proofreader.centerOnPin(p) })
                }
                function onScanRotationChanged() {
                    const pin = proofreader.activeLocatedPin()
                    if (pin) Qt.callLater(function() { const p = proofreader.activeLocatedPin(); if (p) proofreader.centerOnPin(p) })
                }
            }

            Shortcut {
                sequence: "Alt+Shift+Left"
                enabled: omrComparePane.visible && omrComparePane.studio.controller.hasScore && !omrComparePane.studio.controller.sidecarBusy
                    && proofreader.enabled && proofreader.checks.length > 0
                    && !omrComparePane.studio.textInputFocused && !omrComparePane.studio.controller.isNoteInput
                    && !omrComparePane.studio.showCommandPalette && !omrComparePane.studio.showJianpuLightbox
                    && !omrComparePane.studio.controller.showAboutModal
                    && !omrComparePane.studio.controller.showExtensionsModal && !omrComparePane.studio.controller.showOnboardingModal
                onActivated: proofreader.move(-1)
            }
            Shortcut {
                sequence: "Alt+Shift+Right"
                enabled: omrComparePane.visible && omrComparePane.studio.controller.hasScore && !omrComparePane.studio.controller.sidecarBusy
                    && proofreader.enabled && proofreader.checks.length > 0
                    && !omrComparePane.studio.textInputFocused && !omrComparePane.studio.controller.isNoteInput
                    && !omrComparePane.studio.showCommandPalette && !omrComparePane.studio.showJianpuLightbox
                    && !omrComparePane.studio.controller.showAboutModal
                    && !omrComparePane.studio.controller.showExtensionsModal && !omrComparePane.studio.controller.showOnboardingModal
                onActivated: proofreader.move(1)
            }
            Connections {
                target: omrComparePane.studio.controller
                function onScoreStateChanged() {
                    if (!omrComparePane.studio.controller.showOmrCompare) return
                    // Codex P06: Active located Stage 3.9 pin takes precedence over stale measure-box scroll!
                    const activePin = proofreader.activeLocatedPin()
                    if (activePin) {
                        proofreader.centerOnPin(activePin)
                        return
                    }
                    const hl = omrComparePane.studio.controller.activeScanHighlight || ({})
                    if (!Boolean(hl.valid) || Number(hl.page || 0) !== omrComparePane.studio.controller.omrComparePageIndex
                        || scanImg.width <= 0 || scanImg.height <= 0) return
                    const rawCenterX = (Number(hl.x || 0) + Number(hl.width || 0) * 0.5) * scanImg.width
                    const rawCenterY = (Number(hl.y || 0) + Number(hl.height || 0) * 0.5) * scanImg.height
                    const pt = scanImg.mapToItem(scanBox, rawCenterX, rawCenterY)
                    const maxX = Math.max(0, scanFlick.contentWidth - scanFlick.width)
                    const maxY = Math.max(0, scanFlick.contentHeight - scanFlick.height)
                    scanFlick.contentX = Math.max(0, Math.min(maxX, scanBox.x + pt.x - scanFlick.width / 2))
                    scanFlick.contentY = Math.max(0, Math.min(maxY, scanBox.y + pt.y - scanFlick.height / 2))
                }
            }

            MouseArea {
                anchors.fill: parent
                acceptedButtons: Qt.NoButton
                onWheel: function(wheel) {
                    if (wheel.modifiers & Qt.ControlModifier) {
                        if (wheel.angleDelta.y > 0) omrComparePane.studio.scanZoom = Math.min(3.0, omrComparePane.studio.scanZoom + 0.12)
                        else if (wheel.angleDelta.y < 0) omrComparePane.studio.scanZoom = Math.max(0.4, omrComparePane.studio.scanZoom - 0.12)
                        wheel.accepted = true
                    } else {
                        wheel.accepted = false
                    }
                }
            }
        }
    }
}
