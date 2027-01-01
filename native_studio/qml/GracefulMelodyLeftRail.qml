/*
 * SPDX-License-Identifier: GPL-3.0-only
 * 丝竹雅韵 (Graceful Melody) v0.6.0 — Option A "Vienna Urtext" Warm Stone Left Workflow Rail
 * Custom fine-stroke vector iconography + smooth sliding Seal Vermilion active indicator.
 */

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts

import MuseScore.AppShell

Rectangle {
    id: root

    readonly property bool isMac: Qt.platform.os === "osx"
    width: root.isMac ? 62 : 68
    clip: true
    color: root.railBg
    Behavior on color { ColorAnimation { duration: 160; easing.type: Easing.OutCubic } }

    GracefulMelodyController {
        id: gm
        Component.onCompleted: gm.init()
    }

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
    readonly property color railBg: dark ? "#1E2127" : "#EFECE4"
    readonly property color railBorder: dark ? "#2E343E" : "#E2DBD0"
    readonly property color hoverBg: dark ? "#2A2F39" : "#E6E0D4"
    readonly property color activeBg: dark ? "#3E232A" : "#F6E6E8"
    readonly property color activeBorder: dark ? "#6E3945" : "#E9CACE"
    readonly property color accentCol: dark ? "#D95B6D" : "#9E2A3B"
    readonly property color activeFg: dark ? "#FFD6DC" : "#9E2A3B"
    readonly property color inkNormal: dark ? "#C3CBD8" : "#4E4841"
    readonly property color inkMuted: dark ? "#8E97A8" : "#6B655D"

    // Map activeMode (1=top Intake, 0=Edit, 2=Split, 3=Jianpu, 4=Terms) to exact vertical indicator Y
    function activeIndicatorY() {
        if (gm.activeMode === 1) return intakeBtn.y + (intakeBtn.height - 26) / 2
        for (var i = 0; i < stage2Rep.count; ++i) {
            var it = stage2Rep.itemAt(i)
            if (it && it.modelData && it.modelData.idx === gm.activeMode) {
                return it.y + (it.height - 26) / 2
            }
        }
        return intakeBtn.y + 14
    }

    // Crisp custom geometric vector icon painter (consistent 1.65px stroke, zero Unicode slop)
    component RailGlyph: Canvas {
        property string kind: "edit"
        property color strokeColor: "#4E4841"
        width: 22; height: 22
        onStrokeColorChanged: requestPaint()
        onKindChanged: requestPaint()
        onPaint: {
            var ctx = getContext("2d")
            ctx.reset()
            ctx.strokeStyle = strokeColor
            ctx.fillStyle = strokeColor
            ctx.lineWidth = 1.65
            ctx.lineCap = "round"
            ctx.lineJoin = "round"
            if (kind === "intake") {
                // Scanner frame + laser bar
                ctx.beginPath()
                ctx.moveTo(4, 8); ctx.lineTo(4, 4.5); ctx.lineTo(7.5, 4.5)
                ctx.moveTo(14.5, 4.5); ctx.lineTo(18, 4.5); ctx.lineTo(18, 8)
                ctx.moveTo(18, 14); ctx.lineTo(18, 17.5); ctx.lineTo(14.5, 17.5)
                ctx.moveTo(7.5, 17.5); ctx.lineTo(4, 17.5); ctx.lineTo(4, 14)
                ctx.moveTo(6, 11); ctx.lineTo(16, 11)
                ctx.stroke()
            } else if (kind === "edit") {
                // Fine editorial quill / pen stroke
                ctx.beginPath()
                ctx.moveTo(15.5, 4.2); ctx.lineTo(17.8, 6.5); ctx.lineTo(8.2, 16.1); ctx.lineTo(4.6, 17.4); ctx.lineTo(5.9, 13.8); ctx.closePath()
                ctx.moveTo(13.2, 6.5); ctx.lineTo(15.5, 8.8)
                ctx.moveTo(12, 17.5); ctx.lineTo(18, 17.5)
                ctx.stroke()
            } else if (kind === "split") {
                // Dual orchestral part sheets
                ctx.beginPath()
                ctx.roundedRect(3.5, 4.5, 6.2, 13, 1.5, 1.5)
                ctx.roundedRect(12.3, 4.5, 6.2, 13, 1.5, 1.5)
                ctx.moveTo(11, 8.5); ctx.lineTo(11, 13.5)
                ctx.stroke()
            } else if (kind === "jianpu") {
                // Refined numeral notation mark
                ctx.font = "bold 10.5px " + (root.uiFont ? ("'" + root.uiFont + "'") : "sans-serif")
                ctx.textAlign = "center"
                ctx.textBaseline = "middle"
                ctx.fillText("123", 11, 10)
                ctx.beginPath()
                ctx.moveTo(4.5, 16.2); ctx.lineTo(17.5, 16.2)
                ctx.stroke()
            } else if (kind === "terms") {
                // Crisp musical sharp sign
                ctx.beginPath()
                ctx.moveTo(8.2, 3.8); ctx.lineTo(7.4, 18.2)
                ctx.moveTo(14.6, 3.8); ctx.lineTo(13.8, 18.2)
                ctx.moveTo(4.8, 9.2); ctx.lineTo(17.4, 7.6)
                ctx.moveTo(4.6, 14.4); ctx.lineTo(17.2, 12.8)
                ctx.stroke()
            } else if (kind === "packs") {
                // Modular 4-tile grid
                ctx.beginPath()
                ctx.roundedRect(4, 4, 5.8, 5.8, 1.3, 1.3)
                ctx.roundedRect(12.2, 4, 5.8, 5.8, 1.3, 1.3)
                ctx.roundedRect(4, 12.2, 5.8, 5.8, 1.3, 1.3)
                ctx.roundedRect(12.2, 12.2, 5.8, 5.8, 1.3, 1.3)
                ctx.stroke()
            } else {
                // Minimal info circle
                ctx.beginPath()
                ctx.arc(11, 11, 7.2, 0, Math.PI * 2)
                ctx.moveTo(11, 10.3); ctx.lineTo(11, 14.8)
                ctx.stroke()
                ctx.beginPath()
                ctx.arc(11, 7.6, 0.9, 0, Math.PI * 2)
                ctx.fill()
            }
        }
    }

    // Hairline right divider
    Rectangle {
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.bottom: parent.bottom
        width: 1
        color: root.railBorder
    }

    // Smooth-gliding 3px Seal Vermilion active mode indicator (focal motion!)
    Rectangle {
        id: activeSlideBar
        x: 0
        y: colLayout.y + root.activeIndicatorY()
        width: 3
        height: 26
        radius: 2
        color: root.accentCol
        z: 5
        Behavior on y { NumberAnimation { duration: 210; easing.type: Easing.OutCubic } }
        Behavior on color { ColorAnimation { duration: 150 } }
    }

    ColumnLayout {
        id: colLayout
        anchors.fill: parent
        anchors.topMargin: root.isMac ? 8 : 10
        anchors.bottomMargin: root.isMac ? 8 : 10
        anchors.leftMargin: root.isMac ? 5 : 7
        anchors.rightMargin: root.isMac ? 5 : 7
        spacing: root.isMac ? 4 : 5

        // Stage I: Paper/PDF/Photo Intake & Electronic Score Entry
        Text {
            Layout.alignment: Qt.AlignHCenter
            Layout.maximumWidth: parent.width - 2
            elide: Text.ElideRight
            text: root.tr("Ⅰ 进谱", "I IN")
            font.family: root.uiFont
            font.pixelSize: 10
            font.bold: true
            color: root.inkMuted
        }

        Rectangle {
            id: intakeBtn
            readonly property bool active: gm.activeMode === 1

            Layout.fillWidth: true
            height: root.isMac ? 46 : 52
            radius: 9
            clip: true
            color: active ? root.activeBg : (intakeMa.containsMouse ? root.hoverBg : "transparent")
            border.width: active ? 1 : 0
            border.color: root.activeBorder
            scale: intakeMa.pressed ? 0.95 : 1.0
            Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }
            Behavior on color { ColorAnimation { duration: 140; easing.type: Easing.OutCubic } }

            ColumnLayout {
                anchors.centerIn: parent
                width: parent.width - 4
                spacing: 3
                RailGlyph {
                    Layout.alignment: Qt.AlignHCenter
                    kind: "intake"
                    strokeColor: intakeBtn.active ? root.activeFg : root.inkNormal
                }
                Text {
                    Layout.alignment: Qt.AlignHCenter
                    Layout.maximumWidth: parent.width
                    elide: Text.ElideRight
                    text: root.tr("进谱", "Intake")
                    font.family: root.uiFont
                    font.pixelSize: root.isMac ? 11 : 12
                    font.bold: intakeBtn.active
                    color: intakeBtn.active ? root.activeFg : root.inkNormal
                }
            }

            MouseArea {
                id: intakeMa
                objectName: "rail1"
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: {
                    gm.activeMode = 1
                    gm.studioPanelVisible = true
                    gm.navigateToNotation()
                }
            }
        }

        // Hairline stage divider
        Rectangle {
            Layout.fillWidth: true
            Layout.leftMargin: 6
            Layout.rightMargin: 6
            Layout.topMargin: 2
            Layout.bottomMargin: 2
            height: 1
            color: root.railBorder
        }

        Text {
            Layout.alignment: Qt.AlignHCenter
            Layout.maximumWidth: parent.width - 2
            elide: Text.ElideRight
            text: root.tr("Ⅱ 电子谱", "II SCORE")
            font.family: root.uiFont
            font.pixelSize: 10
            font.bold: true
            color: root.inkMuted
        }

        Repeater {
            id: stage2Rep
            model: [
                { idx: 0, kind: "edit", zh: "精修", en: "Edit" },
                { idx: 2, kind: "split", zh: "拆合", en: "Split" },
                { idx: 3, kind: "jianpu", zh: "简谱", en: "Jianpu" },
                { idx: 4, kind: "terms", zh: "符号", en: "Terms" }
            ]

            delegate: Rectangle {
                id: railBtn
                required property var modelData
                readonly property bool active: gm.activeMode === modelData.idx

                Layout.fillWidth: true
                height: root.isMac ? 46 : 52
                radius: 9
                clip: true
                color: active ? root.activeBg : (railMa.containsMouse ? root.hoverBg : "transparent")
                border.width: active ? 1 : 0
                border.color: root.activeBorder
                scale: railMa.pressed ? 0.95 : 1.0
                Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }
                Behavior on color { ColorAnimation { duration: 140; easing.type: Easing.OutCubic } }

                ColumnLayout {
                    anchors.centerIn: parent
                    width: parent.width - 4
                    spacing: 3
                    RailGlyph {
                        Layout.alignment: Qt.AlignHCenter
                        kind: railBtn.modelData.kind
                        strokeColor: railBtn.active ? root.activeFg : root.inkNormal
                    }
                    Text {
                        Layout.alignment: Qt.AlignHCenter
                        Layout.maximumWidth: parent.width
                        elide: Text.ElideRight
                        text: root.tr(railBtn.modelData.zh, railBtn.modelData.en)
                        font.family: root.uiFont
                        font.pixelSize: root.isMac ? 11 : 12
                        font.bold: railBtn.active
                        color: railBtn.active ? root.activeFg : root.inkNormal
                    }
                }

                MouseArea {
                    id: railMa
                    objectName: "rail" + railBtn.modelData.idx
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: {
                        gm.activeMode = railBtn.modelData.idx
                        gm.studioPanelVisible = true
                        gm.navigateToNotation()
                    }
                }
            }
        }

        Item { Layout.fillHeight: true }

        // Bottom Utility Buttons (Extensions & About)
        Rectangle {
            Layout.fillWidth: true
            height: root.isMac ? 44 : 48
            radius: 9
            clip: true
            color: gm.showExtensionsModal ? root.activeBg : (exMa.containsMouse ? root.hoverBg : "transparent")
            border.width: gm.showExtensionsModal ? 1 : 0
            border.color: root.activeBorder
            scale: exMa.pressed ? 0.95 : 1.0
            Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }
            Behavior on color { ColorAnimation { duration: 130; easing.type: Easing.OutCubic } }

            ColumnLayout {
                anchors.centerIn: parent
                width: parent.width - 4
                spacing: 2
                RailGlyph {
                    Layout.alignment: Qt.AlignHCenter
                    kind: "packs"
                    strokeColor: gm.showExtensionsModal ? root.activeFg : root.inkNormal
                }
                Text {
                    Layout.alignment: Qt.AlignHCenter
                    Layout.maximumWidth: parent.width
                    elide: Text.ElideRight
                    text: root.tr("扩展", "Packs")
                    font.family: root.uiFont; font.pixelSize: root.isMac ? 10 : 11; font.bold: gm.showExtensionsModal
                    color: gm.showExtensionsModal ? root.activeFg : root.inkNormal
                }
            }

            MouseArea {
                id: exMa
                objectName: "openExtensions"
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: gm.showExtensionsModal = !gm.showExtensionsModal
            }
        }

        Rectangle {
            Layout.fillWidth: true
            height: root.isMac ? 44 : 48
            radius: 9
            clip: true
            color: gm.showAboutModal ? root.activeBg : (abMa.containsMouse ? root.hoverBg : "transparent")
            border.width: gm.showAboutModal ? 1 : 0
            border.color: root.activeBorder
            scale: abMa.pressed ? 0.95 : 1.0
            Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }
            Behavior on color { ColorAnimation { duration: 130; easing.type: Easing.OutCubic } }

            ColumnLayout {
                anchors.centerIn: parent
                width: parent.width - 4
                spacing: 2
                RailGlyph {
                    Layout.alignment: Qt.AlignHCenter
                    kind: "about"
                    strokeColor: gm.showAboutModal ? root.activeFg : root.inkNormal
                }
                Text {
                    Layout.alignment: Qt.AlignHCenter
                    Layout.maximumWidth: parent.width
                    elide: Text.ElideRight
                    text: root.tr("关于", "About")
                    font.family: root.uiFont; font.pixelSize: root.isMac ? 10 : 11; font.bold: gm.showAboutModal
                    color: gm.showAboutModal ? root.activeFg : root.inkNormal
                }
            }

            MouseArea {
                id: abMa
                objectName: "openAbout"
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: gm.showAboutModal = !gm.showAboutModal
            }
        }
    }
}
