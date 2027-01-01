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

QQC.ComboBox {
    id: spc
    required property var studio
    property int targetIndex: 0
    function syncCurrentIndex() {
        const want = spc.count > 0 ? Math.max(0, Math.min(spc.targetIndex, spc.count - 1)) : -1
        if (spc.currentIndex !== want) spc.currentIndex = want
    }
    Component.onCompleted: syncCurrentIndex()
    onTargetIndexChanged: syncCurrentIndex()
    onModelChanged: syncCurrentIndex()
    onCountChanged: syncCurrentIndex()

    Layout.fillWidth: true
    Layout.minimumWidth: 0
    implicitHeight: 30
    font.family: spc.studio.uiFont
    font.pixelSize: 12
    enabled: !spc.studio.controller.sidecarBusy
    background: Rectangle {
        radius: 6
        color: spc.hovered ? spc.studio.chipHover : spc.studio.fieldBg
        border.width: 1
        border.color: spc.activeFocus || spc.popup.visible ? spc.studio.accentCol : spc.studio.lineCol
    }
    indicator: Text {
        x: spc.width - width - 9
        y: (spc.availableHeight - height) / 2
        text: "▾"
        font.family: spc.studio.uiFont
        font.pixelSize: 12
        color: spc.studio.textSecondary
    }
    contentItem: Text {
        leftPadding: 10
        rightPadding: (spc.indicator ? spc.indicator.width : 12) + 16
        text: spc.displayText
        font: spc.font
        color: spc.studio.textPrimary
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
    }
    delegate: QQC.ItemDelegate {
        id: spcItem
        required property int index
        required property var modelData
        width: spcItem.ListView.view ? spcItem.ListView.view.width : Math.max(0, spc.width - 6)
        implicitHeight: 28
        highlighted: spc.highlightedIndex === index
        contentItem: Text {
            text: String(spcItem.modelData)
            font.family: spc.studio.uiFont
            font.pixelSize: 12
            font.bold: spc.currentIndex === spcItem.index
            color: spc.currentIndex === spcItem.index ? spc.studio.chipActiveText : spc.studio.textPrimary
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
        }
        background: Rectangle {
            color: spc.currentIndex === spcItem.index
                   ? spc.studio.chipActiveBg
                   : (spcItem.highlighted || spcItem.hovered ? spc.studio.chipHover : spc.studio.cardBg)
        }
    }
    popup: QQC.Popup {
        y: spc.height + 2
        topMargin: 6
        bottomMargin: 6
        width: spc.width
        implicitHeight: Math.min(260, contentItem.implicitHeight + 6)
        padding: 3
        contentItem: ListView {
            clip: true
            implicitHeight: contentHeight
            model: spc.popup.visible ? spc.delegateModel : null
            currentIndex: spc.highlightedIndex
            boundsBehavior: Flickable.StopAtBounds
            QQC.ScrollBar.vertical: QQC.ScrollBar { policy: QQC.ScrollBar.AsNeeded }
        }
        background: Rectangle {
            radius: 7
            color: spc.studio.cardBg
            border.width: 1
            border.color: spc.studio.lineCol
        }
    }
    QQC.ToolTip.visible: spc.hovered && !spc.popup.visible && spc.displayText.length > 0
    QQC.ToolTip.delay: 400
    QQC.ToolTip.text: spc.displayText
}
