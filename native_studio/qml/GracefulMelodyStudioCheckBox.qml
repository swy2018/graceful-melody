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
    id: cbRoot
    required property var studio
    property bool checked: false
    property string text: ""
    signal clicked()

    implicitWidth: cbRow.implicitWidth
    implicitHeight: 22
    height: 22
    opacity: enabled ? 1.0 : 0.45
    activeFocusOnTab: enabled
    Accessible.role: Accessible.CheckBox
    Accessible.name: cbRoot.text
    Accessible.checked: cbRoot.checked
    Accessible.checkable: true
    Accessible.onToggleAction: if (cbRoot.enabled) cbRoot.clicked()
    Keys.onSpacePressed: function(ev) {
        if (cbRoot.enabled) {
            cbRoot.clicked()
            ev.accepted = true
        }
    }

    Rectangle {
        visible: cbRoot.activeFocus
        anchors.fill: parent
        anchors.margins: -2
        radius: 5
        color: "transparent"
        border.width: 2
        border.color: cbRoot.studio.accentCol
    }

    RowLayout {
        id: cbRow
        anchors.fill: parent
        spacing: 7

        Rectangle {
            width: 16; height: 16; radius: 4
            Layout.alignment: Qt.AlignVCenter
            color: cbRoot.checked ? cbRoot.studio.accentCol : (cbMa.containsMouse ? cbRoot.studio.chipHover : cbRoot.studio.fieldBg)
            border.width: cbRoot.activeFocus ? 2 : 1
            border.color: (cbRoot.checked || cbRoot.activeFocus) ? cbRoot.studio.accentCol : (cbMa.containsMouse ? cbRoot.studio.textSecondary : cbRoot.studio.lineCol)
            scale: cbMa.pressed ? 0.92 : 1.0
            Behavior on scale { NumberAnimation { duration: 100; easing.type: Easing.OutCubic } }
            Behavior on color { ColorAnimation { duration: 120; easing.type: Easing.OutCubic } }

            Text {
                anchors.centerIn: parent
                visible: cbRoot.checked
                text: "✓"
                font.family: cbRoot.studio.uiFont
                font.pixelSize: 11
                font.bold: true
                color: "#FFFFFF"
            }
        }

        Text {
            Layout.fillWidth: true
            Layout.alignment: Qt.AlignVCenter
            text: cbRoot.text
            font.family: cbRoot.studio.uiFont
            font.pixelSize: 12
            color: cbRoot.studio.textPrimary
            elide: Text.ElideRight
        }
    }

    MouseArea {
        id: cbMa
        anchors.fill: parent
        hoverEnabled: true
        enabled: cbRoot.enabled
        cursorShape: Qt.PointingHandCursor
        onClicked: cbRoot.clicked()
    }
}
