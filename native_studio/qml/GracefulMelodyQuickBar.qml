/*
 * SPDX-License-Identifier: GPL-3.0-only
 * LEGACY / DEPRECATED: Not compiled into GracefulMelody v0.5.0+
 * (superseded by GracefulMelodyTitleBar.qml / GracefulMelodyLeftRail.qml / GracefulMelodyCentralHost.qml).
 * Retained intact in source tree for historical reference only.
 * 丝竹雅韵 (Graceful Melody) — Top Studio Quick Bar (History / Studio / Theme / ZH-EN)
 */

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts

import Muse.Ui
import Muse.UiComponents
import MuseScore.AppShell

Item {
    id: root

    implicitWidth: row.implicitWidth + 24
    implicitHeight: 34
    width: implicitWidth
    height: implicitHeight

    GracefulMelodyController {
        id: gm
        Component.onCompleted: gm.init()
    }

    RowLayout {
        id: row
        anchors.verticalCenter: parent.verticalCenter
        anchors.left: parent.left
        anchors.leftMargin: 2
        spacing: 4

        // Prominent Photoshop-style History toggle
        Rectangle {
            implicitWidth: histLabel.implicitWidth + 10
            implicitHeight: 26
            radius: 4
            color: histMa.containsMouse ? ui.theme.accentColor : ui.theme.buttonColor
            border.width: 1
            border.color: ui.theme.strokeColor

            StyledTextLabel {
                id: histLabel
                anchors.centerIn: parent
                text: gm.isZhLang ? "历史" : "History"
                font: ui.theme.bodyBoldFont
                color: "#FFFFFF"
            }

            MouseArea {
                id: histMa
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: gm.toggleHistoryPanel()
            }
        }

        // Studio Dock toggle
        Rectangle {
            implicitWidth: studioPanelLabel.implicitWidth + 10
            implicitHeight: 26
            radius: 4
            color: spMa.containsMouse ? ui.theme.accentColor : ui.theme.buttonColor
            border.width: 1
            border.color: ui.theme.strokeColor

            StyledTextLabel {
                id: studioPanelLabel
                anchors.centerIn: parent
                text: gm.isZhLang ? "精修" : "Studio"
                font: ui.theme.bodyFont
                color: ui.theme.fontPrimaryColor
            }

            MouseArea {
                id: spMa
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: gm.toggleStudioPanel()
            }
        }

        // Dark Studio / Warm Urtext Light toggle
        Rectangle {
            implicitWidth: themeLabel.implicitWidth + 10
            implicitHeight: 26
            radius: 4
            color: themeMa.containsMouse ? ui.theme.accentColor : ui.theme.buttonColor
            border.width: 1
            border.color: ui.theme.strokeColor

            StyledTextLabel {
                id: themeLabel
                anchors.centerIn: parent
                text: gm.isDarkMode
                      ? (gm.isZhLang ? "暗夜" : "Dark")
                      : (gm.isZhLang ? "暖纸" : "Light")
                font: ui.theme.bodyFont
                color: ui.theme.fontPrimaryColor
            }

            MouseArea {
                id: themeMa
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: gm.toggleTheme()
            }
        }

        // ZH / EN Bilingual toggle
        Rectangle {
            implicitWidth: langLabel.implicitWidth + 10
            implicitHeight: 26
            radius: 4
            color: langMa.containsMouse ? ui.theme.accentColor : ui.theme.buttonColor
            border.width: 1
            border.color: ui.theme.strokeColor

            StyledTextLabel {
                id: langLabel
                anchors.centerIn: parent
                text: gm.isZhLang ? "中/EN" : "EN/中"
                font: ui.theme.bodyFont
                color: ui.theme.fontPrimaryColor
            }

            MouseArea {
                id: langMa
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: gm.toggleLanguage()
            }
        }
    }
}
