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
    id: overlaysRoot
    required property var studio
    property alias commandPaletteOverlay: commandPaletteOverlay
    property alias cmdSearchInput: cmdSearchInput
    property alias cmdListView: cmdListView
    anchors.fill: parent
    z: 60

    // =========================================================================
    // Enlarged Jianpu Preview Lightbox Overlay (Wheel Zoom + Esc to Close)
    // =========================================================================
    Rectangle {
        id: jianpuLightbox
        anchors.fill: parent
        z: 80
        visible: overlaysRoot.studio.showJianpuLightbox && overlaysRoot.studio.matchingJianpu && overlaysRoot.studio.controller.jianpuPreviewPath.length > 0
        color: "#CC16181D"
        focus: visible
        Keys.onEscapePressed: overlaysRoot.studio.showJianpuLightbox = false

        MouseArea {
            anchors.fill: parent
            onClicked: overlaysRoot.studio.showJianpuLightbox = false
        }

        Rectangle {
            anchors.centerIn: parent
            width: Math.min(parent.width - 64, 960)
            height: Math.min(parent.height - 64, 780)
            radius: 10
            color: overlaysRoot.studio.cardBg
            border.width: 1; border.color: overlaysRoot.studio.lineCol

            MouseArea { anchors.fill: parent } // swallow backdrop clicks inside card

            ColumnLayout {
                anchors.fill: parent; spacing: 0

                Rectangle {
                    Layout.fillWidth: true; height: 42; color: overlaysRoot.studio.panelBg; radius: 10
                    RowLayout {
                        anchors.fill: parent; anchors.leftMargin: 14; anchors.rightMargin: 10; spacing: 8
                        Text { Layout.fillWidth: true; text: overlaysRoot.studio.tr("简谱高清放大预览（滚轮缩放 · Esc 关闭）", "Jianpu Enlarged Preview (Wheel zoom · Esc close)"); font.family: overlaysRoot.studio.uiFont; font.pixelSize: 14; font.bold: true; color: overlaysRoot.studio.textPrimary }
                        Rectangle {
                            implicitWidth: 52; height: 26; radius: 5; color: overlaysRoot.studio.chipBg; border.width: 1; border.color: overlaysRoot.studio.lineCol
                            Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: Math.round(overlaysRoot.studio.jianpuLightboxZoom * 100) + "%"; font.family: overlaysRoot.studio.uiFont; font.pixelSize: 12; color: overlaysRoot.studio.textPrimary }
                            MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: overlaysRoot.studio.jianpuLightboxZoom = 1.0 }
                        }
                        Rectangle {
                            implicitWidth: 54; height: 26; radius: 5; color: overlaysRoot.studio.accentCol
                            Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: overlaysRoot.studio.tr("关闭", "Close"); font.family: overlaysRoot.studio.uiFont; font.pixelSize: 12; font.bold: true; color: "#FFFFFF" }
                            MouseArea { objectName: "closeJp"; anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: overlaysRoot.studio.showJianpuLightbox = false }
                        }
                    }
                }

                Flickable {
                    id: lbFlick
                    Layout.fillWidth: true; Layout.fillHeight: true
                    clip: true
                    boundsBehavior: Flickable.StopAtBounds
                    contentWidth: Math.max(width, lbImg.width + 24)
                    contentHeight: Math.max(height, lbImg.height + 24)
                    QQC.ScrollBar.vertical: QQC.ScrollBar { policy: QQC.ScrollBar.AsNeeded }
                    QQC.ScrollBar.horizontal: QQC.ScrollBar { policy: QQC.ScrollBar.AsNeeded }

                    Image {
                        id: lbImg
                        x: Math.max(12, (lbFlick.width - width) / 2)
                        y: 12
                        source: overlaysRoot.studio.controller.jianpuPreviewPath
                        width: Math.max(400, (lbFlick.width - 32) * overlaysRoot.studio.jianpuLightboxZoom)
                        height: sourceSize.width > 0 ? Math.round(width * (sourceSize.height / sourceSize.width)) : Math.round(width * 1.414)
                        fillMode: Image.PreserveAspectFit
                        smooth: true
                    }

                    MouseArea {
                        anchors.fill: parent
                        acceptedButtons: Qt.NoButton
                        onWheel: function(wheel) {
                            if (wheel.angleDelta.y > 0) overlaysRoot.studio.jianpuLightboxZoom = Math.min(3.0, overlaysRoot.studio.jianpuLightboxZoom + 0.15)
                            else overlaysRoot.studio.jianpuLightboxZoom = Math.max(0.5, overlaysRoot.studio.jianpuLightboxZoom - 0.15)
                        }
                    }
                }
            }
        }
    }

    // =========================================================================
    // Unclean-Exit Crash Recovery Banner (Only visible when recovery backup exists)
    // =========================================================================
    Rectangle {
        id: crashRecoveryBanner
        visible: overlaysRoot.studio.controller.hasCrashRecovery
        z: 65
        anchors.top: parent.top
        anchors.topMargin: 10
        anchors.horizontalCenter: parent.horizontalCenter
        width: Math.min(parent.width - 40, 680)
        height: 44
        radius: 8
        color: overlaysRoot.studio.warnBg
        border.width: 1.5
        border.color: overlaysRoot.studio.warnBorder

        RowLayout {
            anchors.fill: parent
            anchors.leftMargin: 14
            anchors.rightMargin: 10
            spacing: 10

            Text {
                Layout.fillWidth: true
                text: overlaysRoot.studio.zh
                      ? ("检测到上次异常退出前的未保存备份：「" + overlaysRoot.studio.controller.crashRecoveryTitle + "」")
                      : ("Unsaved backup found from previous unexpected exit: " + overlaysRoot.studio.controller.crashRecoveryTitle)
                font.family: overlaysRoot.studio.uiFont
                font.pixelSize: 13
                font.bold: true
                color: overlaysRoot.studio.warnText
                elide: Text.ElideRight
            }

            Rectangle {
                implicitWidth: restoreLbl.implicitWidth + 18
                height: 28
                radius: 5
                color: restoreMa.containsMouse ? overlaysRoot.studio.accentHover : overlaysRoot.studio.accentCol
                Text {
                    id: restoreLbl
                    anchors.centerIn: parent
                    text: overlaysRoot.studio.tr("恢复未保存乐谱", "Restore Score")
                    font.family: overlaysRoot.studio.uiFont
                    font.pixelSize: 12
                    font.bold: true
                    color: "#FFFFFF"
                }
                MouseArea {
                    id: restoreMa
                    objectName: "restoreRecoveryBtn"
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: overlaysRoot.studio.controller.restoreCrashRecovery()
                }
            }

            Rectangle {
                implicitWidth: dismissLbl.implicitWidth + 14
                height: 28
                radius: 5
                color: dismissMa.containsMouse ? overlaysRoot.studio.chipHover : overlaysRoot.studio.cardBg
                border.width: 1
                border.color: overlaysRoot.studio.warnBorder
                Text {
                    id: dismissLbl
                    anchors.centerIn: parent
                    text: overlaysRoot.studio.tr("忽略", "Dismiss")
                    font.family: overlaysRoot.studio.uiFont
                    font.pixelSize: 12
                    color: overlaysRoot.studio.textPrimary
                }
                MouseArea {
                    id: dismissMa
                    objectName: "dismissRecoveryBtn"
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: overlaysRoot.studio.controller.dismissCrashRecovery()
                }
            }
        }
    }

    // =========================================================================
    // v0.9.1 First-Run 3-Step Orchestral Quick-Start Onboarding Overlay
    // =========================================================================
    Rectangle {
        id: onboardingModal
        objectName: "onboardingModal"
        anchors.fill: parent
        z: 82
        visible: overlaysRoot.studio.controller.showOnboardingModal
        color: "#88191D24"

        MouseArea {
            anchors.fill: parent
            onClicked: overlaysRoot.studio.controller.dismissOnboarding()
        }

        Shortcut {
            sequence: "Escape"
            enabled: overlaysRoot.studio.controller.showOnboardingModal && !overlaysRoot.studio.controller.showAboutModal && !overlaysRoot.studio.controller.showExtensionsModal && !overlaysRoot.studio.showCommandPalette
            onActivated: overlaysRoot.studio.controller.dismissOnboarding()
        }

        Rectangle {
            anchors.centerIn: parent
            width: Math.min(parent.width - 64, 620)
            height: obCol.implicitHeight + 44
            radius: 14
            color: overlaysRoot.studio.cardBg
            border.width: 1.5
            border.color: overlaysRoot.studio.chipActiveBorder

            MouseArea { anchors.fill: parent } // absorb clicks inside card

            ColumnLayout {
                id: obCol
                anchors.fill: parent; anchors.margins: 22; spacing: 14

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 12
                    ColumnLayout {
                        Layout.fillWidth: true; spacing: 3
                        Text {
                            Layout.fillWidth: true; wrapMode: Text.WordWrap
                            text: overlaysRoot.studio.tr("欢迎使用丝竹雅韵 · 交响乐团制谱与谱务工作台", "Welcome to Graceful Melody Orchestral Studio")
                            font.family: overlaysRoot.studio.uiFont; font.pixelSize: 17; font.bold: true; color: overlaysRoot.studio.textPrimary
                        }
                        Text {
                            Layout.fillWidth: true; wrapMode: Text.WordWrap
                            text: overlaysRoot.studio.tr("从纸质扫谱到演出分谱，三步完成谱务工作流", "From scanned pages to concert parts in three steps")
                            font.family: overlaysRoot.studio.uiFont; font.pixelSize: 12; color: overlaysRoot.studio.textSecondary
                        }
                    }
                    Rectangle {
                        Layout.alignment: Qt.AlignTop
                        width: 28; height: 28; radius: 6
                        color: obCloseMa.containsMouse ? overlaysRoot.studio.chipHover : "transparent"
                        Text { anchors.centerIn: parent; text: "×"; font.pixelSize: 18; color: overlaysRoot.studio.textSecondary }
                        MouseArea { id: obCloseMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: overlaysRoot.studio.controller.dismissOnboarding() }
                    }
                }

                Repeater {
                    model: [
                        {
                            num: "01",
                            zhT: "进谱与原稿对照（左侧「进谱」）",
                            enT: "1. Intake & Side-by-Side Scan Sync",
                            zhD: "直接打开 .mscz / .musicxml 电子谱，或拖入 PDF 与拍摄乐谱进行光学识谱，画布与原稿小节位置实时联动。",
                            enD: "Open .mscz/.musicxml directly or drop PDF/photos for OMR with live scan highlight linkage."
                        },
                        {
                            num: "02",
                            zhT: "乐团谱务台原位精修（左侧「拆合 → 乐团谱务台」）",
                            enT: "2. In-Place Orchestral Librarian Desk",
                            zhD: "总谱/分谱实音勘误、首席弓法同步、排练层剥离、Vi–de 删节、管乐并谱拆谱与移调代吹均可原位刷新并随时撤销。",
                            enD: "Errata diff, bowing propagation, rehearsal layer, Vi-de cuts, wind condensing, and transposition—all in-place and undoable."
                        },
                        {
                            num: "03",
                            zhT: "智能翻页与骑马钉送印（制谱出版 / 顶部「导出 PDF」）",
                            enT: "3. Smart Page Turns & Concert Booklet PDF",
                            zhD: "自动对齐奇数页休止符翻页窗口（无空拍自动标 V.S.），套用 B4 / 9×12\" 音乐厅纸型导出双面骑马钉分谱册 PDF。",
                            enD: "Align odd-page turns to rests (with V.S. warnings), apply B4/9×12\" concert layout, and export 2-up duplex booklet PDFs."
                        }
                    ]
                    delegate: Rectangle {
                        id: obStep
                        required property var modelData
                        Layout.fillWidth: true
                        implicitHeight: obStepIn.implicitHeight + 18
                        radius: 9; color: overlaysRoot.studio.fieldBg; border.width: 1; border.color: overlaysRoot.studio.lineCol
                        RowLayout {
                            id: obStepIn
                            anchors.fill: parent; anchors.margins: 10; spacing: 12
                            Rectangle {
                                width: 32; height: 32; radius: 8; color: overlaysRoot.studio.chipActiveBg; border.width: 1; border.color: overlaysRoot.studio.chipActiveBorder
                                Text { anchors.centerIn: parent; text: obStep.modelData.num; font.family: overlaysRoot.studio.uiFont; font.pixelSize: 12; font.bold: true; color: overlaysRoot.studio.chipActiveText }
                            }
                            ColumnLayout {
                                Layout.fillWidth: true; spacing: 2
                                Text { text: overlaysRoot.studio.tr(obStep.modelData.zhT, obStep.modelData.enT); font.family: overlaysRoot.studio.uiFont; font.pixelSize: 13; font.bold: true; color: overlaysRoot.studio.textPrimary; Layout.fillWidth: true; wrapMode: Text.WordWrap }
                                Text { text: overlaysRoot.studio.tr(obStep.modelData.zhD, obStep.modelData.enD); font.family: overlaysRoot.studio.uiFont; font.pixelSize: 12; color: overlaysRoot.studio.textSecondary; Layout.fillWidth: true; wrapMode: Text.WordWrap }
                            }
                        }
                    }
                }

                RowLayout {
                    Layout.fillWidth: true; spacing: 10
                    Text {
                        text: overlaysRoot.studio.isMac
                            ? overlaysRoot.studio.tr("快捷键：⌘K 指令面板 · ⌘Z / ⇧⌘Z 撤销重做 · 随时可在「关于」重开引导", "Shortcuts: ⌘K Command Palette · ⌘Z / ⇧⌘Z Undo/Redo · Reopen anytime from About")
                            : overlaysRoot.studio.tr("快捷键：Ctrl+K 指令面板 · Ctrl+Z / Ctrl+Y 撤销重做 · 随时可在「关于」重开引导", "Shortcuts: Ctrl+K Command Palette · Ctrl+Z / Ctrl+Y Undo/Redo · Reopen anytime from About")
                        font.family: overlaysRoot.studio.uiFont; font.pixelSize: 11; color: overlaysRoot.studio.textSecondary
                        Layout.fillWidth: true; wrapMode: Text.WordWrap
                    }
                    Rectangle {
                        implicitWidth: obStartTxt.implicitWidth + 28; height: 34; radius: 7
                        color: obStartMa.containsMouse ? overlaysRoot.studio.accentHover : overlaysRoot.studio.accentCol
                        Text { id: obStartTxt; anchors.centerIn: parent; text: overlaysRoot.studio.tr("开始使用", "Get Started"); font.family: overlaysRoot.studio.uiFont; font.pixelSize: 13; font.bold: true; color: "#FFFFFF" }
                        MouseArea { id: obStartMa; objectName: "dismissOnboardingBtn"; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: overlaysRoot.studio.controller.dismissOnboarding() }
                    }
                }
            }
        }
    }

    // =========================================================================
    // v0.9.5 Native Ctrl+K Orchestral Command Palette Overlay
    // =========================================================================
    Rectangle {
        id: commandPaletteOverlay
        objectName: "commandPaletteOverlay"
        anchors.fill: parent
        z: 86
        visible: overlaysRoot.studio.showCommandPalette
        color: "#88191D24"

        readonly property var allCommands: [
            { id: "auto_prepare", catZh: "登台出版", catEn: "Stage", zh: "一键整谱登台准备（排序+同步+提示音+智能翻页）", en: "One-Click Stage Auto-Prepare", kw: "stage ready prepare auto order sync cue turns 登台 准备 排练", needsScore: true },
            { id: "readiness_audit", catZh: "登台出版", catEn: "Stage", zh: "登台前 5 维就绪体检评分", en: "5-Pillar Pre-Concert Readiness Audit", kw: "readiness audit gate check 体检 认证 就绪", needsScore: true },
            { id: "readiness_pdf", catZh: "登台出版", catEn: "Stage", zh: "导出登台前乐团就绪认证证书 PDF", en: "Export Stage-Readiness Certificate PDF", kw: "certificate readiness pdf 证书 导出", needsScore: true },
            { id: "notation_hygiene", catZh: "精修规范", catEn: "Hygiene", zh: "一键补全礼貌临时记号与渐强弱/重力度清理", en: "Apply Courtesy Accidentals & Wedge/Dynamic Hygiene", kw: "courtesy cautionary accidental wedge hairpin dynamic 礼貌 临时记号 渐强 清理", needsScore: true },
            { id: "export_bowing_pkg", catZh: "首席弓法", catEn: "Bowings", zh: "导出首席弓法与奏法模板包 (.gmbow.json)", en: "Export Concertmaster Bowing Package (.gmbow.json)", kw: "bowing export template gmbow concertmaster 弓法 导出 首席", needsScore: true },
            { id: "import_bowing_pkg", catZh: "首席弓法", catEn: "Bowings", zh: "导入并应用首席弓法模板包 (.gmbow.json)…", en: "Import & Apply Bowing Package (.gmbow.json)…", kw: "bowing import template gmbow concertmaster 弓法 导入 首席", needsScore: true },
            { id: "percussion_plan", catZh: "打击乐", catEn: "Percussion", zh: "计算打击乐最少乐手排兵与定音鼓改调表", en: "Analyze Percussion Player Assignment & Timpani Tuning", kw: "percussion timpani drums tuning players 打击乐 定音鼓 排兵 调音", needsScore: true },
            { id: "percussion_pdf", catZh: "打击乐", catEn: "Percussion", zh: "导出打击乐排兵与定音鼓调音单 PDF", en: "Export Percussion & Timpani Assignment Sheet PDF", kw: "percussion timpani pdf assignment 打击乐 定音鼓 导出", needsScore: true },
            { id: "conductor_roadmap", catZh: "指挥蓝图", catEn: "Conductor", zh: "计算指挥结构与排练号精确计时蓝图 (MM:SS)", en: "Analyze Conductor Structural & Wall-Clock Timing Roadmap", kw: "conductor roadmap timing tempo meter rehearsal 指挥 蓝图 计时 时长", needsScore: true },
            { id: "conductor_roadmap_pdf", catZh: "指挥蓝图", catEn: "Conductor", zh: "导出指挥台结构与排练计时蓝图 PDF", en: "Export Conductor Podium Timing Blueprint PDF", kw: "conductor roadmap pdf podium 指挥 蓝图 导出", needsScore: true },
            { id: "audit_bowings", catZh: "首席弓法", catEn: "Bowings", zh: "弦乐跨声部逆弓与拨奏未闭环 (pizz.→arco) 质检", en: "Audit String Bowing Conflicts & Dangling pizz./con sord.", kw: "bowing audit pizz arco mute conflict strings 弦乐 弓法 拨奏 冲突 质检", needsScore: true },
            { id: "simplify_enharmonics", catZh: "精修规范", catEn: "Enharmonic", zh: "一键简化极端调号 (7♯/7♭) 与重升降等音（实音不变）", en: "Simplify Extreme Keys & Double-Accidental Enharmonics", kw: "enharmonic simplify key sharp flat double 等音 简化 调号 重升 重降", needsScore: true },
            { id: "audit_playability", catZh: "音域呼吸", catEn: "Playability", zh: "全团乐器物理音域与管乐呼吸窗口质检", en: "Audit Orchestral Instrument Ranges & Wind Breath Windows", kw: "range playability breath wind brass out of range 音域 呼吸 换气 管乐 质检", needsScore: true },
            { id: "auto_insert_breaths", catZh: "音域呼吸", catEn: "Playability", zh: "为管乐长乐句自动插入 XSD 合规换气记号", en: "Auto-Insert Wind/Brass Breath Marks at Phrase Boundaries", kw: "breath mark wind brass phrase auto insert 换气 呼吸 管乐 自动", needsScore: true },
            { id: "backprop_part", catZh: "谱务同步", catEn: "Back-Prop", zh: "将修订后的分谱弓法/力度反向回写至当前总谱…", en: "Back-Propagate Edited Part Markings into Full Score…", kw: "backprop part score sync merge bowings dynamics 分谱 回写 同步 总谱", needsScore: true },
            { id: "concert_program_pdf", catZh: "音乐会", catEn: "Program", zh: "选择多部曲目生成音乐会总时长与舞台换场矩阵 PDF…", en: "Build Multi-Work Concert Program & Stage Changeover Matrix PDF…", kw: "concert program changeover intermission stagehand pdf 音乐会 节目单 换场 中场", needsScore: false, needsSidecar: true },
            { id: "audit_doubling_mutes", catZh: "管乐切换", catEn: "Changeover", zh: "木管换乐器与铜管/弦乐弱音器物理切换时长质检", en: "Audit Woodwind Doublings & Brass/String Mute Changeovers", kw: "doubling mute piccolo english horn sordino changeover 换乐器 弱音器 切换 短笛 英国管", needsScore: true },
            { id: "auto_insert_prep_cues", catZh: "管乐切换", catEn: "Changeover", zh: "为换乐器与弱音器长休止窗口自动插入预备提示", en: "Auto-Insert Advance Prep Cues for Doublings & Mutes", kw: "prep cue doubling mute advance warning 预备 提示 换乐器 弱音器 自动", needsScore: true },
            { id: "doubling_mute_pdf", catZh: "管乐切换", catEn: "Changeover", zh: "导出换乐器与弱音器切换提示单 PDF", en: "Export Doubling & Mute Changeover Cue Sheet PDF", kw: "doubling mute cue sheet pdf 换乐器 弱音器 提示单 导出", needsScore: true },
            { id: "apply_errata_fixes", catZh: "勘误修复", catEn: "Errata", zh: "依据权威总谱一键修复当前分谱勘误（移调调号/拍号/排练号/速度/力度）…", en: "Auto-Apply Authoritative Full Score Errata Fixes to Part…", kw: "errata autofix sync score part key time rehearsal 勘误 修复 同步 分谱 总谱", needsScore: true },
            { id: "rehearsal_click_track", catZh: "指挥节拍", catEn: "Click-Track", zh: "导出含真实反复与排练号标记的排练节拍轨标准 MIDI", en: "Export Expanded Rehearsal Click-Track & Tempo-Map MIDI", kw: "click track metronome midi tempo map daw markers 节拍轨 节拍器 速度 排练", needsScore: true },
            { id: "optimize_multirests", catZh: "休止排版", catEn: "Multi-Rest", zh: "按指挥地标安全重建全团多小节休止符并标 TACET", en: "Rebuild Landmark-Safe Multi-Measure Rests & TACET", kw: "multirest tacet rest bars break landmark 多小节休止 休止符 排版", needsScore: true },
            { id: "extract_excerpt", catZh: "考团选段", catEn: "Excerpt", zh: "无损抽离当前选区考团/分声部排练选段 (.musicxml)…", en: "Extract State-Carrying Audition / Rehearsal Excerpt…", kw: "excerpt audition cut bars sectional extract 选段 考团 抽离 片段", needsScore: true },
            { id: "library_manifest_pdf", catZh: "谱库归档", catEn: "Archive", zh: "导出谱库出入库与谱夹清点单 A4 PDF", en: "Export Orchestra Library Check-In/Out Manifest PDF", kw: "library manifest inventory checkout pdf folders 谱库 清单 出入库 谱夹", needsScore: true },
            { id: "tour_archive_zip", catZh: "谱库归档", catEn: "Archive", zh: "打包巡演与谱库完整归档 ZIP（含总谱/分谱/清单/SHA-256）", en: "Export SHA-256 Verified Tour & Library Archive ZIP", kw: "tour archive zip library backup sha256 manifest 巡演 归档 打包 备份", needsScore: true },
            { id: "concert_pitch", catZh: "总谱视图", catEn: "Pitch", zh: "无损切换为实音总谱 (C 调总谱)", en: "Convert Full Score to Concert Pitch (C Score)", kw: "concert pitch c score 实音 总谱 移调", needsScore: true },
            { id: "transposed_pitch", catZh: "总谱视图", catEn: "Pitch", zh: "无损切换为移调乐器记谱总谱", en: "Convert Full Score to Transposed Written Score", kw: "transposed written score 移调 记谱 总谱", needsScore: true },
            { id: "standardize_order", catZh: "编制规范", catEn: "Order", zh: "按标准交响乐团顺序重排总谱并加声部括号", en: "Standardize Orchestral Score Order & Brackets", kw: "order barenreiter bracket family 顺序 编制 括号 重排", needsScore: true },
            { id: "piano_reduction", catZh: "指挥缩谱", catEn: "Reduction", zh: "生成独立双行实音指挥/排练钢琴缩谱", en: "Synthesize Standalone 2-Staff Piano Reduction", kw: "piano reduction rehearsal vocal 钢琴 缩谱 排练", needsScore: true },
            { id: "instrumentation_audit", catZh: "编制规范", catEn: "Audit", zh: "Daniels 编制简记、各声部音域核查与时长估算", en: "Daniels Instrumentation, Range Audit & Timing", kw: "daniels instrumentation range duration 编制 音域 时长", needsScore: true },
            { id: "optimize_turns", catZh: "出版翻页", catEn: "Turns", zh: "智能对齐奇数页休止符翻页（自动标 V.S.）", en: "Optimize Odd-Page Turns (Rests + V.S.)", kw: "page turn vs rest layout 翻页 休止符 出版", needsScore: true },
            { id: "stage_desk_kit", catZh: "出版送印", catEn: "Print", zh: "生成全团登台谱台印制包 ZIP（带首席/分台盖章）", en: "Export Stage-Ready Orchestra Desk Kit (ZIP)", kw: "desk kit zip print parts stamp 谱台 分发 印制", needsScore: true },
            { id: "booklet_pdf", catZh: "出版送印", catEn: "Print", zh: "拼版导出双面骑马钉小册子 PDF", en: "Export Duplex Saddle-Stitch Booklet PDF", kw: "booklet duplex pdf print 骑马钉 小册子 打印", needsScore: true },
            { id: "consistency_audit", catZh: "总谱质检", catEn: "Audit", zh: "全团结构一致性体检（拍号/排练号/反复/延长号）", en: "Full-Orchestra Structural Consistency Audit", kw: "consistency meter rehearsal repeat fermata 一致性 排练号", needsScore: true },
            { id: "sync_structural", catZh: "总谱质检", catEn: "Sync", zh: "一键向全团声部同步排练号、速度与反复记号", en: "Sync Rehearsal Marks, Tempos & Repeats to All Parts", kw: "sync structural rehearsal tempo repeat 同步 排练号", needsScore: true },
            { id: "strip_rehearsal", catZh: "原典还原", catEn: "Urtext", zh: "剥离排练铅笔层并恢复纯净原典版 (Urtext)", en: "Strip Rehearsal Pencil Layer to Urtext", kw: "urtext strip rehearsal pencil layer 原典 铅笔层", needsScore: true },
            { id: "mode_omr", catZh: "工作区", catEn: "Mode", zh: "切换至「进谱与 AI 识谱」工作区", en: "Switch to Score Intake & OMR Workspace", kw: "omr scan pdf photo 识谱 进谱 扫描", needsScore: false },
            { id: "mode_librarian", catZh: "工作区", catEn: "Mode", zh: "切换至「乐团谱务台 · 出版与整理」", en: "Open Orchestral Librarian & Publishing Desk", kw: "librarian desk publishing parts 谱务 分谱 出版", needsScore: false },
            { id: "mode_jianpu", catZh: "工作区", catEn: "Mode", zh: "切换至「五线谱 ↔ 简谱互转」工作区", en: "Switch to Staff <-> Jianpu Workspace", kw: "jianpu numbered notation 简谱 五线谱", needsScore: false },
            { id: "export_pdf", catZh: "文件导出", catEn: "File", zh: "快速导出当前总谱高清矢量 PDF", en: "Quick Export Current Score as Vector PDF", kw: "export pdf vector 导出", needsScore: true },
            { id: "undo_action", catZh: "编辑", catEn: "Edit", zh: "撤销上一步操作 (Ctrl+Z)", en: "Undo Last Action (Ctrl+Z)", kw: "undo revert 撤销", needsScore: true }
        ]

        readonly property var filteredCommands: {
            const q = overlaysRoot.studio.cmdPaletteQuery.trim().toLowerCase()
            if (!q.length) return allCommands
            const terms = q.split(/\s+/).filter(function(t) { return t.length > 0 })
            return allCommands.filter(function(item) {
                const hay = (item.zh + " " + item.en + " " + item.catZh + " " + item.catEn + " " + item.kw).toLowerCase()
                return terms.every(function(t) { return hay.indexOf(t) >= 0 })
            })
        }

        function isCommandDisabled(cmd) {
            if (!cmd) return true
            if (cmd.id === "undo_action") {
                return !overlaysRoot.studio.controller.hasScore || overlaysRoot.studio.controller.sidecarBusy || !(overlaysRoot.studio.controller.canUndo || overlaysRoot.studio.controller.nativeCanUndo)
            }
            if (Boolean(cmd.needsSidecar) && overlaysRoot.studio.controller.sidecarBusy) return true
            return Boolean(cmd.needsScore) && (!overlaysRoot.studio.controller.hasScore || overlaysRoot.studio.controller.sidecarBusy)
        }

        function firstEnabledIndex(list) {
            for (var i = 0; i < list.length; ++i) {
                if (!isCommandDisabled(list[i])) return i
            }
            return 0
        }

        function stepCommandIndex(delta) {
            const list = filteredCommands
            const n = list.length
            if (n <= 0) return
            var idx = Math.max(0, Math.min(overlaysRoot.studio.cmdPaletteIndex, n - 1))
            for (var tries = 0; tries < n; ++tries) {
                idx = (idx + delta + n) % n
                if (!isCommandDisabled(list[idx])) {
                    overlaysRoot.studio.cmdPaletteIndex = idx
                    cmdListView.positionViewAtIndex(idx, ListView.Contain)
                    return
                }
            }
            overlaysRoot.studio.cmdPaletteIndex = (overlaysRoot.studio.cmdPaletteIndex + delta + n) % n
            cmdListView.positionViewAtIndex(overlaysRoot.studio.cmdPaletteIndex, ListView.Contain)
        }

        function runSelectedCommand() {
            const list = filteredCommands
            if (list.length <= 0) return
            const idx = Math.max(0, Math.min(overlaysRoot.studio.cmdPaletteIndex, list.length - 1))
            executeCommand(list[idx])
        }

        onFilteredCommandsChanged: {
            const list = filteredCommands
            if (list.length <= 0) {
                overlaysRoot.studio.cmdPaletteIndex = 0
                return
            }
            if (overlaysRoot.studio.cmdPaletteIndex < 0 || overlaysRoot.studio.cmdPaletteIndex >= list.length || isCommandDisabled(list[overlaysRoot.studio.cmdPaletteIndex])) {
                overlaysRoot.studio.cmdPaletteIndex = firstEnabledIndex(list)
            }
            cmdListView.positionViewAtIndex(overlaysRoot.studio.cmdPaletteIndex, ListView.Contain)
        }

        Keys.onDownPressed: function(ev) {
            stepCommandIndex(1)
            ev.accepted = true
        }
        Keys.onUpPressed: function(ev) {
            stepCommandIndex(-1)
            ev.accepted = true
        }
        Keys.onReturnPressed: function(ev) {
            runSelectedCommand()
            ev.accepted = true
        }
        Keys.onEnterPressed: function(ev) {
            runSelectedCommand()
            ev.accepted = true
        }
        Keys.onEscapePressed: function(ev) {
            overlaysRoot.studio.closeCommandPalette()
            ev.accepted = true
        }

        function executeCommand(cmd) {
            if (!cmd || isCommandDisabled(cmd)) return
            overlaysRoot.studio.closeCommandPalette()
            if (cmd.id !== "export_pdf" && cmd.id !== "undo_action") {
                overlaysRoot.studio.controller.studioPanelVisible = true
            }
            switch (cmd.id) {
            case "auto_prepare":
                overlaysRoot.studio.controller.activeMode = 2; overlaysRoot.studio.showLibrarianTab = true; overlaysRoot.studio.showPublishingTools = true; overlaysRoot.studio.publishingCategory = "audit"
                overlaysRoot.studio.controller.runAutoPrepareStageOnCurrent(overlaysRoot.studio.scoreOrderPreset, overlaysRoot.studio.layoutPreset, overlaysRoot.studio.deskRosterPreset, !overlaysRoot.studio.controller.preferSaveAsCopy); break
            case "readiness_audit":
                overlaysRoot.studio.controller.activeMode = 2; overlaysRoot.studio.showLibrarianTab = true; overlaysRoot.studio.showPublishingTools = true; overlaysRoot.studio.publishingCategory = "audit"
                overlaysRoot.studio.controller.runPreconcertReadinessOnCurrent(overlaysRoot.studio.deskRosterPreset, overlaysRoot.studio.scoreOrderPreset, overlaysRoot.studio.layoutPreset); break
            case "readiness_pdf":
                overlaysRoot.studio.controller.runExportReadinessPdfOnCurrent(overlaysRoot.studio.deskRosterPreset, overlaysRoot.studio.scoreOrderPreset, overlaysRoot.studio.layoutPreset); break
            case "notation_hygiene":
                overlaysRoot.studio.controller.activeMode = 2; overlaysRoot.studio.showLibrarianTab = true; overlaysRoot.studio.showPublishingTools = true; overlaysRoot.studio.publishingCategory = "audit"
                overlaysRoot.studio.controller.runNotationHygieneOnCurrent(overlaysRoot.studio.hygieneStyle, !overlaysRoot.studio.controller.preferSaveAsCopy); break
            case "export_bowing_pkg":
                overlaysRoot.studio.controller.activeMode = 2; overlaysRoot.studio.showLibrarianTab = true; overlaysRoot.studio.showPublishingTools = true; overlaysRoot.studio.publishingCategory = "audit"
                overlaysRoot.studio.controller.runExportBowingTemplateOnCurrent("", "", ""); break
            case "import_bowing_pkg": {
                overlaysRoot.studio.controller.activeMode = 2; overlaysRoot.studio.showLibrarianTab = true; overlaysRoot.studio.showPublishingTools = true; overlaysRoot.studio.publishingCategory = "audit"
                var fp = overlaysRoot.studio.controller.pickLocalFile(overlaysRoot.studio.tr("选择首席弓法包 (.gmbow.json)", "Select Bowing Package (.gmbow.json)"), "Bowing Package (*.gmbow.json *.json)")
                if (fp.length > 0) overlaysRoot.studio.controller.runImportBowingTemplateOnCurrent(fp, false, true, !overlaysRoot.studio.controller.preferSaveAsCopy)
                break
            }
            case "percussion_plan":
                overlaysRoot.studio.controller.activeMode = 2; overlaysRoot.studio.showLibrarianTab = true; overlaysRoot.studio.showPublishingTools = true; overlaysRoot.studio.publishingCategory = "audit"
                overlaysRoot.studio.controller.runAnalyzePercussionOnCurrent(2); break
            case "percussion_pdf":
                overlaysRoot.studio.controller.runExportPercussionPdfOnCurrent(2); break
            case "conductor_roadmap":
                overlaysRoot.studio.controller.activeMode = 2; overlaysRoot.studio.showLibrarianTab = true; overlaysRoot.studio.showPublishingTools = true; overlaysRoot.studio.publishingCategory = "audit"
                overlaysRoot.studio.controller.runConductorRoadmapOnCurrent(24); break
            case "conductor_roadmap_pdf":
                overlaysRoot.studio.controller.runExportConductorRoadmapPdfOnCurrent(24); break
            case "audit_bowings":
                overlaysRoot.studio.controller.activeMode = 2; overlaysRoot.studio.showLibrarianTab = true; overlaysRoot.studio.showPublishingTools = true; overlaysRoot.studio.publishingCategory = "audit"
                overlaysRoot.studio.controller.runAuditStringBowingsOnCurrent(false, !overlaysRoot.studio.controller.preferSaveAsCopy); break
            case "simplify_enharmonics":
                overlaysRoot.studio.controller.activeMode = 2; overlaysRoot.studio.showLibrarianTab = true; overlaysRoot.studio.showPublishingTools = true; overlaysRoot.studio.publishingCategory = "audit"
                overlaysRoot.studio.controller.runSimplifyEnharmonicsOnCurrent(true, !overlaysRoot.studio.controller.preferSaveAsCopy); break
            case "audit_playability":
                overlaysRoot.studio.controller.activeMode = 2; overlaysRoot.studio.showLibrarianTab = true; overlaysRoot.studio.showPublishingTools = true; overlaysRoot.studio.publishingCategory = "audit"
                overlaysRoot.studio.controller.runAuditPlayabilityOnCurrent(12.0, false, !overlaysRoot.studio.controller.preferSaveAsCopy); break
            case "auto_insert_breaths":
                overlaysRoot.studio.controller.activeMode = 2; overlaysRoot.studio.showLibrarianTab = true; overlaysRoot.studio.showPublishingTools = true; overlaysRoot.studio.publishingCategory = "audit"
                overlaysRoot.studio.controller.runAuditPlayabilityOnCurrent(12.0, true, !overlaysRoot.studio.controller.preferSaveAsCopy); break
            case "backprop_part": {
                overlaysRoot.studio.controller.activeMode = 2; overlaysRoot.studio.showLibrarianTab = true; overlaysRoot.studio.showPublishingTools = true; overlaysRoot.studio.publishingCategory = "audit"
                var bpFile = overlaysRoot.studio.controller.pickLocalFile(overlaysRoot.studio.tr("选择已修订的单个分谱 (.musicxml / .mxl)", "Select Edited Part (.musicxml / .mxl)"), "MusicXML (*.musicxml *.xml *.mxl)")
                if (bpFile.length > 0) overlaysRoot.studio.controller.runBackpropPartToScoreOnCurrent(bpFile, "", "bowings_and_dynamics", false, !overlaysRoot.studio.controller.preferSaveAsCopy)
                break
            }
            case "concert_program_pdf": {
                overlaysRoot.studio.controller.activeMode = 2; overlaysRoot.studio.showLibrarianTab = true; overlaysRoot.studio.showPublishingTools = true; overlaysRoot.studio.publishingCategory = "audit"
                var prFiles = overlaysRoot.studio.controller.pickLocalFiles(overlaysRoot.studio.tr("按演出顺序选择音乐会曲目 (.musicxml / .mxl)", "Select Concert Works in Program Order"), "MusicXML (*.musicxml *.xml *.mxl)")
                if (prFiles.length > 0) overlaysRoot.studio.controller.runExportConcertProgramPdf(prFiles, overlaysRoot.studio.tr("交响乐季音乐会节目单", "Subscription Concert Program"), Math.max(1, Math.floor(prFiles.length / 2)), 20, overlaysRoot.studio.deskRosterPreset)
                break
            }
            case "audit_doubling_mutes":
                overlaysRoot.studio.controller.activeMode = 2; overlaysRoot.studio.showLibrarianTab = true; overlaysRoot.studio.showPublishingTools = true; overlaysRoot.studio.publishingCategory = "audit"
                overlaysRoot.studio.controller.runAuditDoublingMutesOnCurrent(false, false, !overlaysRoot.studio.controller.preferSaveAsCopy); break
            case "auto_insert_prep_cues":
                overlaysRoot.studio.controller.activeMode = 2; overlaysRoot.studio.showLibrarianTab = true; overlaysRoot.studio.showPublishingTools = true; overlaysRoot.studio.publishingCategory = "audit"
                overlaysRoot.studio.controller.runAuditDoublingMutesOnCurrent(true, false, !overlaysRoot.studio.controller.preferSaveAsCopy); break
            case "doubling_mute_pdf":
                overlaysRoot.studio.controller.runExportDoublingMutePdfOnCurrent(); break
            case "apply_errata_fixes": {
                overlaysRoot.studio.controller.activeMode = 2; overlaysRoot.studio.showLibrarianTab = true; overlaysRoot.studio.showPublishingTools = true; overlaysRoot.studio.publishingCategory = "audit"
                var refScore = overlaysRoot.studio.controller.pickLocalFile(overlaysRoot.studio.tr("选择权威总谱 (.musicxml / .mxl)", "Select Authoritative Full Score (.musicxml / .mxl)"), "MusicXML (*.musicxml *.xml *.mxl)")
                if (refScore.length > 0) overlaysRoot.studio.controller.runApplyErrataFixesOnCurrent(refScore, "", "rehearsal_mark,time_signature,key_signature,tempo,dynamics", false, !overlaysRoot.studio.controller.preferSaveAsCopy)
                break
            }
            case "rehearsal_click_track":
                overlaysRoot.studio.controller.activeMode = 2; overlaysRoot.studio.showLibrarianTab = true; overlaysRoot.studio.showPublishingTools = true; overlaysRoot.studio.publishingCategory = "audit"
                overlaysRoot.studio.controller.runExportClickTrackMidiOnCurrent(1, true, true); break
            case "optimize_multirests":
                overlaysRoot.studio.controller.activeMode = 2; overlaysRoot.studio.showLibrarianTab = true; overlaysRoot.studio.showPublishingTools = true; overlaysRoot.studio.publishingCategory = "archive"
                overlaysRoot.studio.controller.runOptimizeMultirestsOnCurrent(2, 16, true, !overlaysRoot.studio.controller.preferSaveAsCopy); break
            case "extract_excerpt":
                overlaysRoot.studio.controller.activeMode = 2; overlaysRoot.studio.showLibrarianTab = true; overlaysRoot.studio.showPublishingTools = true; overlaysRoot.studio.publishingCategory = "archive"
                overlaysRoot.studio.controller.runExtractExcerptOnCurrent(0, 0, "", true, "", 0); break
            case "library_manifest_pdf":
                overlaysRoot.studio.controller.activeMode = 2; overlaysRoot.studio.showLibrarianTab = true; overlaysRoot.studio.showPublishingTools = true; overlaysRoot.studio.publishingCategory = "archive"
                overlaysRoot.studio.controller.runExportLibraryManifestPdfOnCurrent(overlaysRoot.studio.deskRosterPreset, "", ""); break
            case "tour_archive_zip":
                overlaysRoot.studio.controller.activeMode = 2; overlaysRoot.studio.showLibrarianTab = true; overlaysRoot.studio.showPublishingTools = true; overlaysRoot.studio.publishingCategory = "archive"
                overlaysRoot.studio.controller.runExportTourArchiveZipOnCurrent(overlaysRoot.studio.deskRosterPreset, "", "", true); break
            case "concert_pitch":
                overlaysRoot.studio.controller.runConvertPitchModeOnCurrent("concert", !overlaysRoot.studio.controller.preferSaveAsCopy, overlaysRoot.studio.pitchModeKeylessBrass); break
            case "transposed_pitch":
                overlaysRoot.studio.controller.runConvertPitchModeOnCurrent("transposed", !overlaysRoot.studio.controller.preferSaveAsCopy, overlaysRoot.studio.pitchModeKeylessBrass); break
            case "standardize_order":
                overlaysRoot.studio.controller.runStandardizeOrderOnCurrent(overlaysRoot.studio.scoreOrderPreset, true, !overlaysRoot.studio.controller.preferSaveAsCopy); break
            case "piano_reduction":
                overlaysRoot.studio.controller.runPianoReductionOnCurrent(false, true, false); break
            case "instrumentation_audit":
                overlaysRoot.studio.controller.activeMode = 2; overlaysRoot.studio.showLibrarianTab = true; overlaysRoot.studio.showPublishingTools = true; overlaysRoot.studio.publishingCategory = "layout"
                overlaysRoot.studio.controller.runAnalyzeInstrumentationOnCurrent(overlaysRoot.studio.deskRosterPreset); break
            case "optimize_turns":
                overlaysRoot.studio.controller.runOptimizePageTurnsOnCurrent(overlaysRoot.studio.layoutPreset, 0, true, !overlaysRoot.studio.controller.preferSaveAsCopy, overlaysRoot.studio.pageTurnStartOnVerso ? 2 : 1); break
            case "stage_desk_kit":
                overlaysRoot.studio.controller.runExportStageDeskKitOnCurrent(overlaysRoot.studio.deskRosterPreset, overlaysRoot.studio.layoutPreset); break
            case "booklet_pdf":
                overlaysRoot.studio.controller.runExportBookletPdfOnCurrent(overlaysRoot.studio.layoutPreset, true); break
            case "consistency_audit":
                overlaysRoot.studio.controller.activeMode = 2; overlaysRoot.studio.showLibrarianTab = true; overlaysRoot.studio.showPublishingTools = false
                overlaysRoot.studio.controller.runAuditScoreConsistencyOnCurrent(); break
            case "sync_structural":
                overlaysRoot.studio.controller.runSyncStructuralMarksOnCurrent(!overlaysRoot.studio.controller.preferSaveAsCopy); break
            case "strip_rehearsal":
                overlaysRoot.studio.controller.runRehearsalLayerOnCurrent("strip", "", !overlaysRoot.studio.controller.preferSaveAsCopy); break
            case "mode_omr":
                overlaysRoot.studio.controller.activeMode = 1; break
            case "mode_librarian":
                overlaysRoot.studio.controller.activeMode = 2; overlaysRoot.studio.showLibrarianTab = true; overlaysRoot.studio.showPublishingTools = true; overlaysRoot.studio.publishingCategory = "all"; break
            case "mode_jianpu":
                overlaysRoot.studio.controller.activeMode = 3; break
            case "export_pdf":
                overlaysRoot.studio.controller.exportCurrentScorePdfQuick(); break
            case "undo_action":
                overlaysRoot.studio.controller.undo(); break
            }
        }

        MouseArea {
            anchors.fill: parent
            onClicked: overlaysRoot.studio.closeCommandPalette()
        }

        Shortcut {
            sequence: "Escape"
            enabled: overlaysRoot.studio.showCommandPalette && !overlaysRoot.studio.controller.showAboutModal && !overlaysRoot.studio.controller.showExtensionsModal && !overlaysRoot.studio.controller.showOnboardingModal
            onActivated: overlaysRoot.studio.closeCommandPalette()
        }

        Rectangle {
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.top: parent.top
            anchors.topMargin: Math.min(84, Math.max(24, parent.height * 0.1))
            width: Math.min(parent.width - 48, 580)
            height: Math.min(parent.height - 96, 480)
            radius: 12
            color: overlaysRoot.studio.cardBg
            border.width: 1.5
            border.color: overlaysRoot.studio.chipActiveBorder

            MouseArea { anchors.fill: parent }

            ColumnLayout {
                anchors.fill: parent
                anchors.margins: 14
                spacing: 10

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    QQC.TextField {
                        id: cmdSearchInput
                        objectName: "cmdSearchInput"
                        Layout.fillWidth: true
                        height: 36
                        leftPadding: 12
                        rightPadding: 12
                        placeholderText: overlaysRoot.studio.tr("搜索交响谱务指令（如 弓法、礼貌记号、打击乐、翻页、登台、缩谱…）", "Search orchestral commands (bowing, courtesy, percussion, readiness…)")
                        font.family: overlaysRoot.studio.uiFont; font.pixelSize: 13; color: overlaysRoot.studio.textPrimary; placeholderTextColor: overlaysRoot.studio.textSecondary
                        background: Rectangle { color: overlaysRoot.studio.fieldBg; radius: 7; border.width: 1.5; border.color: overlaysRoot.studio.accentCol }
                        onTextChanged: {
                            if (overlaysRoot.studio.cmdPaletteQuery !== text) {
                                overlaysRoot.studio.cmdPaletteQuery = text
                                overlaysRoot.studio.cmdPaletteIndex = commandPaletteOverlay.firstEnabledIndex(commandPaletteOverlay.filteredCommands)
                                cmdListView.positionViewAtIndex(overlaysRoot.studio.cmdPaletteIndex, ListView.Contain)
                            }
                        }
                        Keys.onDownPressed: function(ev) {
                            commandPaletteOverlay.stepCommandIndex(1)
                            ev.accepted = true
                        }
                        Keys.onUpPressed: function(ev) {
                            commandPaletteOverlay.stepCommandIndex(-1)
                            ev.accepted = true
                        }
                        Keys.onReturnPressed: function(ev) {
                            commandPaletteOverlay.runSelectedCommand()
                            ev.accepted = true
                        }
                        Keys.onEnterPressed: function(ev) {
                            commandPaletteOverlay.runSelectedCommand()
                            ev.accepted = true
                        }
                        Keys.onEscapePressed: function(ev) {
                            overlaysRoot.studio.closeCommandPalette()
                            ev.accepted = true
                        }
                    }
                    Rectangle {
                        implicitWidth: 52; height: 36; radius: 7
                        color: closePalMa.containsMouse ? overlaysRoot.studio.chipHover : overlaysRoot.studio.chipBg
                        border.width: 1; border.color: overlaysRoot.studio.lineCol
                        Text { anchors.centerIn: parent; text: "Esc"; font.family: overlaysRoot.studio.uiFont; font.pixelSize: 11; font.bold: true; color: overlaysRoot.studio.textSecondary }
                        MouseArea { id: closePalMa; objectName: "closeCommandPaletteBtn"; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: overlaysRoot.studio.closeCommandPalette() }
                    }
                }

                ListView {
                    id: cmdListView
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    clip: true
                    spacing: 4
                    model: commandPaletteOverlay.filteredCommands
                    currentIndex: overlaysRoot.studio.cmdPaletteIndex
                    boundsBehavior: Flickable.StopAtBounds
                    QQC.ScrollBar.vertical: QQC.ScrollBar { policy: QQC.ScrollBar.AsNeeded }

                    delegate: Rectangle {
                        id: cmdRow
                        required property int index
                        required property var modelData
                        readonly property bool sel: overlaysRoot.studio.cmdPaletteIndex === index
                        readonly property bool disabledItem: commandPaletteOverlay.isCommandDisabled(modelData)
                        width: ListView.view.width
                        height: 40
                        radius: 7
                        opacity: disabledItem ? 0.45 : 1.0
                        color: sel ? overlaysRoot.studio.chipActiveBg : (cmdRowMa.containsMouse ? overlaysRoot.studio.chipHover : overlaysRoot.studio.fieldBg)
                        border.width: 1
                        border.color: sel ? overlaysRoot.studio.chipActiveBorder : overlaysRoot.studio.lineCol

                        RowLayout {
                            anchors.fill: parent; anchors.leftMargin: 10; anchors.rightMargin: 10; spacing: 8
                            Rectangle {
                                implicitWidth: catLbl.implicitWidth + 10; height: 20; radius: 4
                                color: cmdRow.sel ? overlaysRoot.studio.accentCol : overlaysRoot.studio.chipBg
                                Text {
                                    id: catLbl; anchors.centerIn: parent
                                    text: overlaysRoot.studio.tr(cmdRow.modelData.catZh, cmdRow.modelData.catEn)
                                    font.family: overlaysRoot.studio.uiFont; font.pixelSize: 10; font.bold: true
                                    color: cmdRow.sel ? "#FFFFFF" : overlaysRoot.studio.textSecondary
                                }
                            }
                            Text {
                                Layout.fillWidth: true
                                text: overlaysRoot.studio.tr(cmdRow.modelData.zh, cmdRow.modelData.en)
                                font.family: overlaysRoot.studio.uiFont; font.pixelSize: 12; font.bold: cmdRow.sel
                                color: cmdRow.sel ? overlaysRoot.studio.chipActiveText : overlaysRoot.studio.textPrimary
                                elide: Text.ElideRight
                            }
                            Text {
                                visible: cmdRow.sel && !cmdRow.disabledItem
                                text: "↵"
                                font.family: overlaysRoot.studio.uiFont; font.pixelSize: 12; font.bold: true; color: overlaysRoot.studio.accentCol
                            }
                        }
                        MouseArea {
                            id: cmdRowMa
                            anchors.fill: parent; hoverEnabled: true
                            enabled: !cmdRow.disabledItem
                            cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                            onPositionChanged: {
                                if (overlaysRoot.studio.cmdPaletteIndex !== cmdRow.index) overlaysRoot.studio.cmdPaletteIndex = cmdRow.index
                            }
                            onClicked: commandPaletteOverlay.executeCommand(cmdRow.modelData)
                        }
                    }
                }

                Text {
                    Layout.fillWidth: true
                    text: overlaysRoot.studio.tr("↑/↓ 选择指令 · Enter 立即执行 · Esc 返回画布（全局快捷键 Ctrl+K）", "↑/↓ Select · Enter Run · Esc Close (Global Shortcut Ctrl+K)")
                    font.family: overlaysRoot.studio.uiFont; font.pixelSize: 11; color: overlaysRoot.studio.textSecondary
                }
            }
        }
    }

    // =========================================================================
    // Global File Drag-and-Drop Router (PDF/Image -> OMR, MSCZ/XML -> Canvas)
    // =========================================================================
    DropArea {
        anchors.fill: parent
        z: 70
        onEntered: function(drag) {
            drag.accepted = drag.hasUrls && drag.urls.length === 1 && overlaysRoot.studio.controller.acceptsFileDrop(drag.urls[0]) && (drag.supportedActions & Qt.CopyAction) !== 0
            if (drag.accepted) {
                drag.accept(Qt.CopyAction)
                overlaysRoot.studio.dragHovering = true
            }
        }
        onExited: overlaysRoot.studio.dragHovering = false
        onDropped: function(drop) {
            overlaysRoot.studio.dragHovering = false
            drop.accepted = drop.hasUrls && drop.urls.length === 1 && overlaysRoot.studio.controller.acceptsFileDrop(drop.urls[0]) && (drop.supportedActions & Qt.CopyAction) !== 0
            if (drop.accepted) {
                drop.accept(Qt.CopyAction)
                overlaysRoot.studio.controller.handleDroppedFile(String(drop.urls[0]))
            }
        }
    }

    Rectangle {
        anchors.fill: parent
        z: 75
        visible: overlaysRoot.studio.dragHovering
        color: "#A8191D24"

        Rectangle {
            anchors.centerIn: parent
            width: Math.min(parent.width - 80, 480)
            height: 140
            radius: 14
            color: overlaysRoot.studio.cardBg
            border.width: 2
            border.color: overlaysRoot.studio.accentCol

            ColumnLayout {
                anchors.centerIn: parent
                spacing: 8
                Text {
                    Layout.alignment: Qt.AlignHCenter
                    text: overlaysRoot.studio.tr("松开鼠标即可智能载入", "Drop File to Open")
                    font.family: overlaysRoot.studio.uiFont; font.pixelSize: 18; font.bold: true; color: overlaysRoot.studio.textPrimary
                }
                Text {
                    Layout.alignment: Qt.AlignHCenter
                    text: overlaysRoot.studio.tr("PDF / 图片进入识谱   ·   MSCZ / MusicXML 直接打开", "PDF / Image to OMR   ·   MSCZ / MusicXML to Score")
                    font.family: overlaysRoot.studio.uiFont; font.pixelSize: 12; color: overlaysRoot.studio.textSecondary
                }
            }
        }
    }
}
