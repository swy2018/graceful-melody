/*
 * SPDX-License-Identifier: GPL-3.0-only
 * 丝竹雅韵 (Graceful Melody) v0.5.0 — Native C++20/Qt6 Commercial Studio Controller
 * Deeply fused into MuseScore 4.7.8 single-process architecture.
 */
#pragma once

#include <QElapsedTimer>
#include <QFile>
#include <QHash>
#include <QNetworkAccessManager>
#include <QNetworkReply>
#include <QObject>
#include <QPointer>
#include <QProcess>
#include <QSet>
#include <QString>
#include <QTimer>
#include <QVariantList>
#include <QVariantMap>
#include <functional>
#include <qqmlintegration.h>

#include "async/asyncable.h"
#include "modularity/ioc.h"
#include "actions/iactionsdispatcher.h"
#include "audio/main/iaudioconfiguration.h"
#include "context/iglobalcontext.h"
#include "global/iinteractive.h"
#include "languages/ilanguagesconfiguration.h"
#include "languages/ilanguagesservice.h"
#include "notation/inotationconfiguration.h"
#include "project/inotationwritersregister.h"
#include "project/iprojectcreator.h"
#include "project/iprojectfilescontroller.h"
#include "ui/iuiconfiguration.h"

namespace mu::appshell {

class GracefulMelodyController : public QObject, public muse::Contextable, public muse::async::Asyncable
{
    Q_OBJECT
    QML_ELEMENT

    // Live score & Photoshop-grade Undo/Redo + Canvas Selection Range status
    Q_PROPERTY(bool hasScore READ hasScore NOTIFY scoreStateChanged)
    Q_PROPERTY(QString scoreTitle READ scoreTitle NOTIFY scoreStateChanged)
    Q_PROPERTY(int measureCount READ measureCount NOTIFY scoreStateChanged)
    Q_PROPERTY(int currentMeasure READ currentMeasure NOTIFY scoreStateChanged)
    Q_PROPERTY(QString currentMeasureLabel READ currentMeasureLabel NOTIFY scoreStateChanged)
    Q_PROPERTY(int selectedStartBar READ selectedStartBar NOTIFY scoreStateChanged)
    Q_PROPERTY(int selectedEndBar READ selectedEndBar NOTIFY scoreStateChanged)
    Q_PROPERTY(QString selectionRangeLabel READ selectionRangeLabel NOTIFY scoreStateChanged)
    Q_PROPERTY(bool canUndo READ canUndo NOTIFY undoStateChanged)
    Q_PROPERTY(bool canRedo READ canRedo NOTIFY undoStateChanged)
    Q_PROPERTY(bool nativeCanUndo READ nativeCanUndo NOTIFY undoStateChanged)
    Q_PROPERTY(bool nativeCanRedo READ nativeCanRedo NOTIFY undoStateChanged)
    Q_PROPERTY(bool preferControllerUndo READ preferControllerUndo NOTIFY undoStateChanged)
    Q_PROPERTY(bool preferControllerRedo READ preferControllerRedo NOTIFY undoStateChanged)
    Q_PROPERTY(QString undoActionName READ undoActionName NOTIFY undoStateChanged)
    Q_PROPERTY(QString redoActionName READ redoActionName NOTIFY undoStateChanged)
    Q_PROPERTY(qint64 inPlaceUndoCompressedBytes READ inPlaceUndoCompressedBytes NOTIFY undoStateChanged)
    Q_PROPERTY(QVariantList partsList READ partsList NOTIFY scoreStateChanged)
    Q_PROPERTY(QVariantList rehearsalMarks READ rehearsalMarks NOTIFY scoreStateChanged)
    Q_PROPERTY(QVariantList recentScores READ recentScores NOTIFY recentScoresChanged)
    Q_PROPERTY(double lastEditLatencyMs READ lastEditLatencyMs NOTIFY statusBannerChanged)
    Q_PROPERTY(QString statusBanner READ statusBanner NOTIFY statusBannerChanged)

    // Unified 丝竹雅韵 shell state (synced across TopBar, LeftRail, CentralHost, Modals)
    Q_PROPERTY(int activeMode READ activeMode WRITE setActiveMode NOTIFY shellStateChanged)
    Q_PROPERTY(bool showClassicMenu READ showClassicMenu WRITE setShowClassicMenu NOTIFY shellStateChanged)
    Q_PROPERTY(bool showAboutModal READ showAboutModal WRITE setShowAboutModal NOTIFY shellStateChanged)
    Q_PROPERTY(bool showExtensionsModal READ showExtensionsModal WRITE setShowExtensionsModal NOTIFY shellStateChanged)
    Q_PROPERTY(bool showOmrCompare READ showOmrCompare WRITE setShowOmrCompare NOTIFY shellStateChanged)
    Q_PROPERTY(QString omrPreviewImagePath READ omrPreviewImagePath NOTIFY sidecarStateChanged)
    Q_PROPERTY(QVariantList omrComparePages READ omrComparePages NOTIFY sidecarStateChanged)
    Q_PROPERTY(int omrComparePageIndex READ omrComparePageIndex NOTIFY sidecarStateChanged)
    Q_PROPERTY(QVariantList scanChecks READ scanChecks NOTIFY sidecarStateChanged)
    Q_PROPERTY(QVariantList omrMeasureConfidence READ omrMeasureConfidence NOTIFY sidecarStateChanged)
    Q_PROPERTY(QVariantList omrMeasureBboxes READ omrMeasureBboxes NOTIFY sidecarStateChanged)
    Q_PROPERTY(QVariantMap activeScanHighlight READ activeScanHighlight NOTIFY scoreStateChanged)
    Q_PROPERTY(double omrOverallConfidence READ omrOverallConfidence NOTIFY sidecarStateChanged)
    Q_PROPERTY(QVariantMap errataReport READ errataReport NOTIFY sidecarStateChanged)
    Q_PROPERTY(QVariantMap consistencyAudit READ consistencyAudit NOTIFY sidecarStateChanged)
    Q_PROPERTY(QVariantMap instrumentationReport READ instrumentationReport NOTIFY sidecarStateChanged)
    Q_PROPERTY(QVariantMap readinessReport READ readinessReport NOTIFY sidecarStateChanged)
    Q_PROPERTY(QVariantMap hygieneReport READ hygieneReport NOTIFY sidecarStateChanged)
    Q_PROPERTY(QVariantMap bowingTemplateReport READ bowingTemplateReport NOTIFY sidecarStateChanged)
    Q_PROPERTY(QVariantMap percussionReport READ percussionReport NOTIFY sidecarStateChanged)
    Q_PROPERTY(QVariantMap conductorRoadmapReport READ conductorRoadmapReport NOTIFY sidecarStateChanged)
    Q_PROPERTY(QVariantMap bowingAuditReport READ bowingAuditReport NOTIFY sidecarStateChanged)
    Q_PROPERTY(QVariantMap enharmonicReport READ enharmonicReport NOTIFY sidecarStateChanged)
    Q_PROPERTY(QVariantMap playabilityReport READ playabilityReport NOTIFY sidecarStateChanged)
    Q_PROPERTY(QVariantMap backpropReport READ backpropReport NOTIFY sidecarStateChanged)
    Q_PROPERTY(QVariantMap concertProgramReport READ concertProgramReport NOTIFY sidecarStateChanged)
    Q_PROPERTY(QVariantMap doublingMuteReport READ doublingMuteReport NOTIFY sidecarStateChanged)
    Q_PROPERTY(QVariantMap errataFixReport READ errataFixReport NOTIFY sidecarStateChanged)
    Q_PROPERTY(QVariantMap clickTrackReport READ clickTrackReport NOTIFY sidecarStateChanged)
    Q_PROPERTY(QVariantMap multirestReport READ multirestReport NOTIFY sidecarStateChanged)
    Q_PROPERTY(QVariantMap excerptReport READ excerptReport NOTIFY sidecarStateChanged)
    Q_PROPERTY(QVariantMap tourArchiveReport READ tourArchiveReport NOTIFY sidecarStateChanged)
    Q_PROPERTY(QVariantMap partbookReport READ partbookReport NOTIFY sidecarStateChanged)
    Q_PROPERTY(QVariantMap partbookAlignPlan READ partbookAlignPlan NOTIFY sidecarStateChanged)
    Q_PROPERTY(QVariantMap batchQueueResult READ batchQueueResult NOTIFY sidecarStateChanged)
    Q_PROPERTY(int rehearsalLayerCount READ rehearsalLayerCount NOTIFY sidecarStateChanged)
    Q_PROPERTY(int originalBars READ originalBars NOTIFY sidecarStateChanged)
    Q_PROPERTY(bool showHistoryTab READ showHistoryTab WRITE setShowHistoryTab NOTIFY shellStateChanged)
    Q_PROPERTY(bool studioPanelVisible READ studioPanelVisible WRITE setStudioPanelVisible NOTIFY shellStateChanged)
    Q_PROPERTY(bool preferSaveAsCopy READ preferSaveAsCopy WRITE setPreferSaveAsCopy NOTIFY shellStateChanged)
    Q_PROPERTY(bool showOnboardingModal READ showOnboardingModal WRITE setShowOnboardingModal NOTIFY shellStateChanged)

    // Studio appearance & 10-language conservatory-verified i18n state
    Q_PROPERTY(bool isDarkMode READ isDarkMode NOTIFY appearanceChanged)
    Q_PROPERTY(bool isZhLang READ isZhLang NOTIFY languageChanged)
    Q_PROPERTY(bool isCjkLang READ isCjkLang NOTIFY languageChanged)
    Q_PROPERTY(QString langCode READ langCode NOTIFY languageChanged)
    Q_PROPERTY(QString langShortLabel READ langShortLabel NOTIFY languageChanged)
    Q_PROPERTY(QVariantList availableLanguages READ availableLanguages CONSTANT)
    Q_PROPERTY(QString uiFontFamily READ uiFontFamily CONSTANT)
    Q_PROPERTY(QString appVersion READ appVersion CONSTANT)
    Q_PROPERTY(bool isPlaying READ isPlaying NOTIFY playbackStateChanged)
    Q_PROPERTY(bool isNoteInput READ isNoteInput NOTIFY playbackStateChanged)
    Q_PROPERTY(bool scoreModified READ scoreModified NOTIFY scoreStateChanged)
    Q_PROPERTY(bool isConcertPitch READ isConcertPitch NOTIFY scoreStateChanged)

    // Rust native theory validation state
    Q_PROPERTY(bool rustValidating READ rustValidating NOTIFY validationChanged)
    Q_PROPERTY(bool validationPassed READ validationPassed NOTIFY validationChanged)
    Q_PROPERTY(int validationErrors READ validationErrors NOTIFY validationChanged)
    Q_PROPERTY(int validationWarnings READ validationWarnings NOTIFY validationChanged)
    Q_PROPERTY(double rustElapsedMs READ rustElapsedMs NOTIFY validationChanged)
    Q_PROPERTY(QString validationSummary READ validationSummary NOTIFY validationChanged)
    Q_PROPERTY(QVariantList validationIssues READ validationIssues NOTIFY validationChanged)

    // Sidecar AI / Async OMR Progress / Split-Merge / Jianpu / Personal Symbols state
    Q_PROPERTY(bool sidecarBusy READ sidecarBusy NOTIFY sidecarStateChanged)
    Q_PROPERTY(int omrProgress READ omrProgress NOTIFY sidecarStateChanged)
    Q_PROPERTY(QString omrActiveJobId READ omrActiveJobId NOTIFY sidecarStateChanged)
    Q_PROPERTY(QString sidecarMessage READ sidecarMessage NOTIFY sidecarStateChanged)
    Q_PROPERTY(QString sidecarError READ sidecarError NOTIFY sidecarStateChanged)
    Q_PROPERTY(QString lastOmrOutputPath READ lastOmrOutputPath NOTIFY sidecarStateChanged)
    Q_PROPERTY(QString lastOmrSummary READ lastOmrSummary NOTIFY sidecarStateChanged)
    Q_PROPERTY(QString omrInputFilePath READ omrInputFilePath WRITE setOmrInputFilePath NOTIFY sidecarStateChanged)
    Q_PROPERTY(bool cueAllowClef READ cueAllowClef WRITE setCueAllowClef NOTIFY sidecarStateChanged)
    Q_PROPERTY(bool cueIncludePercussion READ cueIncludePercussion WRITE setCueIncludePercussion NOTIFY sidecarStateChanged)
    Q_PROPERTY(int scoreRevision READ scoreRevision NOTIFY scoreStateChanged)
    Q_PROPERTY(int notationViewToken READ notationViewToken NOTIFY scoreStateChanged)
    Q_PROPERTY(QVariantList splitPartItems READ splitPartItems NOTIFY sidecarStateChanged)
    Q_PROPERTY(QString splitPartsDir READ splitPartsDir NOTIFY sidecarStateChanged)
    Q_PROPERTY(QString lastMergeOutputPath READ lastMergeOutputPath NOTIFY sidecarStateChanged)
    Q_PROPERTY(QString jianpuPreviewPath READ jianpuPreviewPath NOTIFY sidecarStateChanged)
    Q_PROPERTY(QString lastJianpuPdfPath READ lastJianpuPdfPath NOTIFY sidecarStateChanged)
    Q_PROPERTY(QString jianpuText READ jianpuText NOTIFY sidecarStateChanged)
    Q_PROPERTY(QVariantList theoryTerms READ theoryTerms NOTIFY sidecarStateChanged)
    Q_PROPERTY(QVariantList customSymbols READ customSymbols NOTIFY customSymbolsChanged)
    Q_PROPERTY(QString lastDiagnosticsNotice READ lastDiagnosticsNotice NOTIFY diagnosticsNoticeChanged)

    // Unclean-exit Auto-Save & Crash Recovery state
    Q_PROPERTY(bool hasCrashRecovery READ hasCrashRecovery NOTIFY crashRecoveryChanged)
    Q_PROPERTY(QString crashRecoveryTitle READ crashRecoveryTitle NOTIFY crashRecoveryChanged)
    Q_PROPERTY(QString crashRecoveryTime READ crashRecoveryTime NOTIFY crashRecoveryChanged)

    // Modular In-App Extension & Model Center state
    Q_PROPERTY(QVariantList extensionPacks READ extensionPacks NOTIFY extensionsStateChanged)
    Q_PROPERTY(bool handwrittenGgufReady READ handwrittenGgufReady NOTIFY extensionsStateChanged)
    Q_PROPERTY(bool audiverisReady READ audiverisReady NOTIFY extensionsStateChanged)
    Q_PROPERTY(bool externalOmrReady READ externalOmrReady NOTIFY extensionsStateChanged)
    Q_PROPERTY(QVariantMap omrProviderStatus READ omrProviderStatus NOTIFY extensionsStateChanged)
    Q_PROPERTY(QVariantList omrBillingChannels READ omrBillingChannels NOTIFY extensionsStateChanged)
    Q_PROPERTY(QVariantMap activeBillingOrder READ activeBillingOrder NOTIFY extensionsStateChanged)
    Q_PROPERTY(QString lastPurchasedKey READ lastPurchasedKey NOTIFY extensionsStateChanged)
    Q_PROPERTY(bool lastPurchasedActivated READ lastPurchasedActivated NOTIFY extensionsStateChanged)
    Q_PROPERTY(bool downloadingExtension READ downloadingExtension NOTIFY extensionsStateChanged)
    Q_PROPERTY(QString activeExtensionId READ activeExtensionId NOTIFY extensionsStateChanged)
    Q_PROPERTY(QVariantMap extensionProgress READ extensionProgress NOTIFY extensionsStateChanged)

    // GitHub Releases Updater state
    Q_PROPERTY(bool checkingUpdate READ checkingUpdate NOTIFY updateStateChanged)
    Q_PROPERTY(bool downloadingUpdate READ downloadingUpdate NOTIFY updateStateChanged)
    Q_PROPERTY(QVariantMap updateInfo READ updateInfo NOTIFY updateStateChanged)
    Q_PROPERTY(QVariantMap downloadProgress READ downloadProgress NOTIFY updateStateChanged)

    muse::ContextInject<mu::context::IGlobalContext> globalContext = { this };
    muse::ContextInject<mu::project::IProjectFilesController> projectFilesController = { this };
    muse::ContextInject<mu::project::INotationWritersRegister> writersRegister = { this };
    muse::ContextInject<muse::actions::IActionsDispatcher> dispatcher = { this };
    muse::ContextInject<muse::IInteractive> interactive = { this };
    muse::GlobalInject<muse::ui::IUiConfiguration> uiConfiguration;
    muse::GlobalInject<muse::audio::IAudioConfiguration> audioConfiguration;
    muse::GlobalInject<muse::languages::ILanguagesConfiguration> languagesConfiguration;
    muse::GlobalInject<muse::languages::ILanguagesService> languagesService;
    muse::GlobalInject<mu::notation::INotationConfiguration> notationConfiguration;
    muse::GlobalInject<mu::project::IProjectCreator> projectCreator;

public:
    explicit GracefulMelodyController(QObject* parent = nullptr);
    ~GracefulMelodyController() override;

    // Property getters
    bool hasScore() const { return m_hasScore; }
    QString scoreTitle() const { return m_scoreTitle; }
    int measureCount() const { return m_measureCount; }
    int currentMeasure() const { return m_currentMeasure; }
    QString currentMeasureLabel() const;
    int selectedStartBar() const { return m_barNumbers.value(m_selectedStartBar - 1); }
    int selectedEndBar() const { return m_barNumbers.value(m_selectedEndBar - 1); }
    QString selectionRangeLabel() const;
    bool canUndo() const { return m_canUndo; }
    bool canRedo() const { return m_canRedo; }
    bool nativeCanUndo() const { return m_nativeCanUndo; }
    bool nativeCanRedo() const { return m_nativeCanRedo; }
    bool preferControllerUndo() const { return m_preferControllerUndo; }
    bool preferControllerRedo() const { return m_preferControllerRedo; }
    QString undoActionName() const { return m_undoActionName; }
    QString redoActionName() const { return m_redoActionName; }
    qint64 inPlaceUndoCompressedBytes() const;
    QVariantList partsList() const { return m_partsList; }
    QVariantList rehearsalMarks() const { return m_rehearsalMarks; }
    QVariantList recentScores() const { return m_recentScores; }
    double lastEditLatencyMs() const { return m_lastEditLatencyMs; }
    QString statusBanner() const { return m_statusBanner; }

    int activeMode() const { return m_activeMode; }
    void setActiveMode(int mode);
    bool showClassicMenu() const { return m_showClassicMenu; }
    void setShowClassicMenu(bool v);
    bool showAboutModal() const { return m_showAboutModal; }
    void setShowAboutModal(bool v);
    bool showExtensionsModal() const { return m_showExtensionsModal; }
    void setShowExtensionsModal(bool v);
    bool showOmrCompare() const { return m_showOmrCompare; }
    void setShowOmrCompare(bool v);
    QString omrPreviewImagePath() const { return m_omrPreviewImagePath; }
    QVariantList omrComparePages() const { return m_omrComparePages; }
    int omrComparePageIndex() const { return m_omrComparePageIndex; }
    QVariantList scanChecks() const { return m_scanChecks; }
    QVariantList omrMeasureConfidence() const { return m_omrMeasureConfidence; }
    QVariantList omrMeasureBboxes() const { return m_omrMeasureBboxes; }
    QVariantMap activeScanHighlight() const { return m_activeScanHighlight; }
    double omrOverallConfidence() const { return m_omrOverallConfidence; }
    QVariantMap errataReport() const { return m_errataReport; }
    QVariantMap consistencyAudit() const { return m_consistencyAudit; }
    QVariantMap instrumentationReport() const { return m_instrumentationReport; }
    QVariantMap readinessReport() const { return m_readinessReport; }
    QVariantMap hygieneReport() const { return m_hygieneReport; }
    QVariantMap bowingTemplateReport() const { return m_bowingTemplateReport; }
    QVariantMap percussionReport() const { return m_percussionReport; }
    QVariantMap conductorRoadmapReport() const { return m_conductorRoadmapReport; }
    QVariantMap bowingAuditReport() const { return m_bowingAuditReport; }
    QVariantMap enharmonicReport() const { return m_enharmonicReport; }
    QVariantMap playabilityReport() const { return m_playabilityReport; }
    QVariantMap backpropReport() const { return m_backpropReport; }
    QVariantMap concertProgramReport() const { return m_concertProgramReport; }
    QVariantMap doublingMuteReport() const { return m_doublingMuteReport; }
    QVariantMap errataFixReport() const { return m_errataFixReport; }
    QVariantMap clickTrackReport() const { return m_clickTrackReport; }
    QVariantMap multirestReport() const { return m_multirestReport; }
    QVariantMap excerptReport() const { return m_excerptReport; }
    QVariantMap tourArchiveReport() const { return m_tourArchiveReport; }
    QVariantMap partbookReport() const { return m_partbookReport; }
    QVariantMap partbookAlignPlan() const { return m_partbookAlignPlan; }
    QVariantMap batchQueueResult() const { return m_batchQueueResult; }
    int rehearsalLayerCount() const { return m_rehearsalLayerCount; }
    int originalBars() const { return m_omrOriginalMeasureCount; }
    bool showHistoryTab() const { return m_showHistoryTab; }
    void setShowHistoryTab(bool v);
    bool studioPanelVisible() const { return m_studioPanelVisible; }
    void setStudioPanelVisible(bool v);
    bool preferSaveAsCopy() const { return m_preferSaveAsCopy; }
    void setPreferSaveAsCopy(bool v);
    bool showOnboardingModal() const { return m_showOnboardingModal; }
    void setShowOnboardingModal(bool v);

    bool isDarkMode() const;
    bool isZhLang() const;
    bool isCjkLang() const;
    QString langCode() const;
    QString langShortLabel() const;
    QVariantList availableLanguages() const;
    QString uiFontFamily() const;
    QString appVersion() const { return QStringLiteral("1.0.0-beta3"); }
    bool isPlaying() const;
    bool isNoteInput() const { return m_isNoteInput; }
    bool scoreModified() const { return m_scoreModified; }
    bool isConcertPitch() const { return m_isConcertPitch; }

    bool rustValidating() const { return m_rustValidating; }
    bool validationPassed() const { return m_validationPassed; }
    int validationErrors() const { return m_validationErrors; }
    int validationWarnings() const { return m_validationWarnings; }
    double rustElapsedMs() const { return m_rustElapsedMs; }
    QString validationSummary() const { return m_validationSummary; }
    QVariantList validationIssues() const { return m_validationIssues; }

    bool sidecarBusy() const { return m_sidecarBusy; }
    int omrProgress() const { return m_omrProgress; }
    QString omrActiveJobId() const { return m_omrActiveJobId; }
    QString sidecarMessage() const { return m_sidecarMessage; }
    QString sidecarError() const { return m_sidecarError; }
    QString lastOmrOutputPath() const { return m_lastOmrOutputPath; }
    QString lastOmrSummary() const { return m_lastOmrSummary; }
    QString omrInputFilePath() const { return m_omrInputFilePath; }
    void setOmrInputFilePath(const QString& path);
    bool cueAllowClef() const { return m_cueAllowClef; }
    void setCueAllowClef(bool v);
    bool cueIncludePercussion() const { return m_cueIncludePercussion; }
    void setCueIncludePercussion(bool v);
    int scoreRevision() const { return m_scoreRevision; }
    int notationViewToken() const { return m_notationViewToken; }
    QVariantList splitPartItems() const { return m_splitPartItems; }
    QString splitPartsDir() const { return m_splitPartsDir; }
    QString lastMergeOutputPath() const { return m_lastMergeOutputPath; }
    QString jianpuPreviewPath() const { return m_jianpuPreviewPath; }
    QString lastJianpuPdfPath() const { return m_lastJianpuPdfPath; }
    QString jianpuText() const { return m_jianpuText; }
    QVariantList theoryTerms() const { return m_theoryTerms; }
    QVariantList customSymbols() const { return m_customSymbols; }
    QString lastDiagnosticsNotice() const { return m_lastDiagnosticsNotice; }

    bool hasCrashRecovery() const { return m_hasCrashRecovery; }
    QString crashRecoveryTitle() const { return m_crashRecoveryTitle; }
    QString crashRecoveryTime() const { return m_crashRecoveryTime; }

    QVariantList extensionPacks() const { return m_extensionPacks; }
    bool handwrittenGgufReady() const { return m_handwrittenGgufReady; }
    bool audiverisReady() const { return m_audiverisReady; }
    bool externalOmrReady() const { return m_externalOmrReady; }
    QVariantMap omrProviderStatus() const { return m_omrProviderStatus; }
    QVariantList omrBillingChannels() const { return m_omrBillingChannels; }
    QVariantMap activeBillingOrder() const { return m_activeBillingOrder; }
    QString lastPurchasedKey() const { return m_lastPurchasedKey; }
    bool lastPurchasedActivated() const { return m_lastPurchasedActivated; }
    bool downloadingExtension() const { return m_downloadingExtension; }
    QString activeExtensionId() const { return m_activeExtensionId; }
    QVariantMap extensionProgress() const { return m_extensionProgress; }

    bool checkingUpdate() const { return m_checkingUpdate; }
    bool downloadingUpdate() const { return m_downloadingUpdate; }
    QVariantMap updateInfo() const { return m_updateInfo; }
    QVariantMap downloadProgress() const { return m_downloadProgress; }

    // Lifecycle
    Q_INVOKABLE void init();

    // Instant in-memory C++ score operations (< 25ms, selection-aware, single UndoStack transaction!)
    Q_INVOKABLE void undo();
    Q_INVOKABLE void redo();
    Q_INVOKABLE void toggleHistoryPanel();
    Q_INVOKABLE void toggleConcertPitch();
    Q_INVOKABLE void handleStudioMenuAction(const QString& actionId);
    Q_INVOKABLE void toggleTheme();
    Q_INVOKABLE void toggleLanguage();
    Q_INVOKABLE void setLanguage(const QString& code);
    Q_INVOKABLE QString trPair(const QString& activeLang, const QString& zhText, const QString& enText) const;
    Q_INVOKABLE QString trFmt(const QString& activeLang, const QString& zhText, const QString& enText,
                              const QVariantList& args) const;
    QString trText(const QString& zhText, const QString& enText) const;
    Q_INVOKABLE void jumpToMeasure(int measureNumber, int staffIndex = 0, bool byPosition = false);
    Q_INVOKABLE void selectPartStaff(int staffIndex);
    Q_INVOKABLE bool applyClefConversion(const QString& clefKey, int octaveShift, const QString& measureRange, int staffIndex = -1);
    Q_INVOKABLE bool applyIntervalTranspose(const QString& intervalCode, const QString& measureRange, int staffIndex = -1,
                                            bool transposeKeys = true);
    Q_INVOKABLE bool insertQuickMarking(const QString& marking);
    Q_INVOKABLE void runRustTheoryCheck();

    // Project / File / Diagnostics / Recent Scores integration
    Q_INVOKABLE void openScoreFile(const QString& filePath);
    Q_INVOKABLE void openDemoScore();
    Q_INVOKABLE void loadRecentScores();
    Q_INVOKABLE void clearRecentScores();
    Q_INVOKABLE void navigateToNotation();
    Q_INVOKABLE void navigateToStudio();
    Q_INVOKABLE void toggleStudioPanel();
    Q_INVOKABLE void triggerOpenScore();
    Q_INVOKABLE void triggerNewScore();
    Q_INVOKABLE void triggerSaveScore();
    Q_INVOKABLE void triggerExportScore();
    Q_INVOKABLE void triggerPlayToggle();
    Q_INVOKABLE void triggerNoteInput();
    Q_INVOKABLE void triggerPartsDialog();
    Q_INVOKABLE void triggerMixer();
    Q_INVOKABLE void triggerPalettes();
    Q_INVOKABLE void triggerInspector();
    Q_INVOKABLE void triggerZoomIn();
    Q_INVOKABLE void triggerZoomOut();
    Q_INVOKABLE void triggerZoomReset();
    Q_INVOKABLE void triggerZoomTwoPages();
    Q_INVOKABLE bool exportCurrentScorePdfQuick();
    Q_INVOKABLE bool exportCurrentScorePdfTo(const QString& pdfPath);
    Q_INVOKABLE void batchExportSplitPartsPdf();
    Q_INVOKABLE void batchExportSplitPartsMscz();
    Q_INVOKABLE void openSplitPartsFolder();
    Q_INVOKABLE bool acceptsFileDrop(const QUrl& url) const;
    Q_INVOKABLE void handleDroppedFile(const QString& pathOrUrl);
    Q_INVOKABLE void loadOmrCompareDemo(const QString& imagePath);
    Q_INVOKABLE void setOmrComparePage(int index);
    Q_INVOKABLE bool locateScanCheck(int index, qreal viewWidth, qreal viewHeight);
    Q_INVOKABLE bool dismissScanCheck(int index);
    Q_SIGNAL void scanCheckLocated(qreal x, qreal y, qreal width, qreal height);
    Q_INVOKABLE void openCompareScanFile(const QString& filePath);
    Q_INVOKABLE void repairAndOpenXml(const QString& filePath);
    Q_INVOKABLE QString exportDiagnosticsBundle();
    Q_INVOKABLE bool restoreCrashRecovery();
    Q_INVOKABLE void dismissCrashRecovery();
    Q_INVOKABLE QString pickLocalFile(const QString& title, const QString& filter);
    Q_INVOKABLE QStringList pickLocalFiles(const QString& title, const QString& filter);
    Q_INVOKABLE QString pickSaveFile(const QString& title, const QString& defaultName, const QString& filter);
    Q_INVOKABLE void openExternalUrl(const QString& url);
    Q_INVOKABLE void revealFileInExplorer(const QString& filePath);

    // Sidecar AI/Orchestral Suite actions (async cancellable OMR + Split Page-Turn + Jianpu A4 PDF)
    Q_INVOKABLE void runOmrScan(const QString& inputFilePath, const QString& engine, const QString& pages,
                                bool cleanPencil, bool forceSinglePart);
    Q_INVOKABLE void cancelOmrScan();
    Q_INVOKABLE void invalidateSplitOptions();
    Q_INVOKABLE void runSplitScore(const QString& inputFilePath, bool splitDivisi, bool addMultirest,
                                   bool optimizePageTurns = true, bool addCueNotes = false, bool duplexPageTurns = false);
    Q_INVOKABLE void runSplitCurrentScore(bool splitDivisi, bool addMultirest,
                                          bool optimizePageTurns = true, bool addCueNotes = false, bool duplexPageTurns = false);
    Q_INVOKABLE void runCueNotesOnCurrent(const QString& action, int minRestBars = 8, int cueBars = 2, bool inPlace = true,
                                          bool allowCueClef = false, bool includeUnpitchedTargets = false);
    Q_INVOKABLE void runErrataDiffOnCurrent(const QString& partFilePath, const QString& partId = QString());
    Q_INVOKABLE bool exportErrataMarkdown();
    Q_INVOKABLE void runPropagateBowingsOnCurrent(const QString& sourcePartId, const QStringList& targetPartIds,
                                                  const QString& measureRange, bool includeBowings,
                                                  bool includeArticulations, bool includeFingerings,
                                                  bool includeSlurs, bool tagRehearsalLayer, bool inPlace = true,
                                                  bool overwriteExisting = false, bool requireSameDuration = true);
    Q_INVOKABLE void runVideCutOnCurrent(const QString& measureRange, const QString& mode,
                                         const QString& cutId = QStringLiteral("1"),
                                         bool preserveMeasureNumbers = true, bool inPlace = true);
    Q_INVOKABLE void runRehearsalLayerOnCurrent(const QString& action, const QString& urtextFilePath = QString(), bool inPlace = true);
    Q_INVOKABLE void runCondenseWindsOnCurrent(const QString& partId1, const QString& partId2,
                                               const QString& combinedName = QString(), bool inPlace = true);
    Q_INVOKABLE void runExplodeWindsOnCurrent(const QString& partId, const QString& name1 = QString(),
                                              const QString& name2 = QString(), bool inPlace = true);
    Q_INVOKABLE void runSubstituteInstrumentOnCurrent(const QString& partId, const QString& targetInstrument,
                                                      bool inPlace = true, bool preserveKeylessBrass = false);
    Q_INVOKABLE void runConcertLayoutOnCurrent(const QString& preset = QStringLiteral("b4"),
                                               bool consolidateMultirests = true, bool inPlace = true,
                                               int startPageNumber = 1);
    Q_INVOKABLE void runOptimizePageTurnsOnCurrent(const QString& preset = QStringLiteral("b4"),
                                                   int targetBarsPerPage = 0,
                                                   bool insertVsWarnings = true,
                                                   bool inPlace = true,
                                                   int startPageNumber = 1);
    Q_INVOKABLE void runSplitStringDivisiOnCurrent(const QString& partId, int startBar = 0, int endBar = 0, bool inPlace = true);
    Q_INVOKABLE void runCondenseStringDivisiOnCurrent(const QString& upperPartId, const QString& lowerPartId,
                                                      const QString& combinedName = QString(), bool inPlace = true);
    Q_INVOKABLE void runConvertPartClefOnCurrent(const QString& partId,
                                                 const QString& targetClef = QStringLiteral("auto_ledger"),
                                                 int startBar = 1, int endBar = 0, bool inPlace = true);
    Q_INVOKABLE void runRenumberRehearsalsOnCurrent(const QString& style = QStringLiteral("letters_skip_i"),
                                                    const QString& startLetter = QStringLiteral("A"),
                                                    int intervalBars = 0, bool inPlace = true);
    Q_INVOKABLE void runAuditScoreConsistencyOnCurrent();
    Q_INVOKABLE void runSyncStructuralMarksOnCurrent(bool inPlace = true);
    Q_INVOKABLE void runExportStageDeskKitOnCurrent(const QString& rosterPreset = QStringLiteral("classical_12_10_8_8_6"),
                                                    const QString& paperPreset = QStringLiteral("b4"));
    Q_INVOKABLE void runStandardizeOrderOnCurrent(const QString& preset = QStringLiteral("philharmonic_full"),
                                                  bool addBrackets = true, bool inPlace = true);
    Q_INVOKABLE void runPianoReductionOnCurrent(bool appendToScore = false, bool includeCues = true, bool inPlace = false);
    Q_INVOKABLE void runAnalyzeInstrumentationOnCurrent(const QString& rosterPreset = QStringLiteral("classical_12_10_8_8_6"));
    Q_INVOKABLE void runExportInstrumentationPdfOnCurrent(const QString& rosterPreset = QStringLiteral("classical_12_10_8_8_6"));
    Q_INVOKABLE void runPreconcertReadinessOnCurrent(const QString& rosterPreset = QStringLiteral("classical_12_10_8_8_6"),
                                                     const QString& orderPreset = QStringLiteral("philharmonic_full"),
                                                     const QString& paperPreset = QStringLiteral("b4"));
    Q_INVOKABLE void runExportReadinessPdfOnCurrent(const QString& rosterPreset = QStringLiteral("classical_12_10_8_8_6"),
                                                    const QString& orderPreset = QStringLiteral("philharmonic_full"),
                                                    const QString& paperPreset = QStringLiteral("b4"));
    Q_INVOKABLE void runAutoPrepareStageOnCurrent(const QString& orderPreset = QStringLiteral("philharmonic_full"),
                                                  const QString& paperPreset = QStringLiteral("b4"),
                                                  const QString& rosterPreset = QStringLiteral("classical_12_10_8_8_6"),
                                                  bool inPlace = true);
    Q_INVOKABLE void runConvertPitchModeOnCurrent(const QString& targetMode = QStringLiteral("concert"),
                                                  bool inPlace = true,
                                                  bool keylessBrass = false);
    Q_INVOKABLE void runNotationHygieneOnCurrent(const QString& cautionaryStyle = QStringLiteral("parentheses"), bool inPlace = true);
    Q_INVOKABLE void runExportBowingTemplateOnCurrent(const QString& editionName = QString(),
                                                      const QString& conductor = QString(),
                                                      const QString& concertmaster = QString());
    Q_INVOKABLE void runImportBowingTemplateOnCurrent(const QString& templateFilePath,
                                                      bool overwriteExisting = false,
                                                      bool tagRehearsalLayer = true,
                                                      bool inPlace = true);
    Q_INVOKABLE void runAnalyzePercussionOnCurrent(int minChangeoverBars = 2);
    Q_INVOKABLE void runExportPercussionPdfOnCurrent(int minChangeoverBars = 2);
    Q_INVOKABLE void runConductorRoadmapOnCurrent(int longUnmarkedGap = 24);
    Q_INVOKABLE void runExportConductorRoadmapPdfOnCurrent(int longUnmarkedGap = 24);
    Q_INVOKABLE void runAuditStringBowingsOnCurrent(bool autoFixArco = false, bool inPlace = true);
    Q_INVOKABLE void runSimplifyEnharmonicsOnCurrent(bool preferFlatsAtSix = true, bool inPlace = true);
    Q_INVOKABLE void runAuditPlayabilityOnCurrent(double maxWindBreathBeats = 12.0, bool autoInsertBreaths = false, bool inPlace = true);
    Q_INVOKABLE void runBackpropPartToScoreOnCurrent(const QString& partFilePath,
                                                     const QString& targetPartId = QString(),
                                                     const QString& syncScope = QStringLiteral("bowings_and_dynamics"),
                                                     bool tagRehearsalLayer = false,
                                                     bool inPlace = true);
    Q_INVOKABLE void runExportConcertProgramPdf(const QStringList& filePaths,
                                                const QString& programTitle = QStringLiteral("Subscription Concert Program"),
                                                int intermissionAfter = 1,
                                                int intermissionMinutes = 20,
                                                const QString& rosterPreset = QStringLiteral("classical_12_10_8_8_6"));
    Q_INVOKABLE void runAuditDoublingMutesOnCurrent(bool autoInsertPrepCues = false,
                                                    bool tagRehearsalLayer = false,
                                                    bool inPlace = true);
    Q_INVOKABLE void runExportDoublingMutePdfOnCurrent();
    Q_INVOKABLE void runApplyErrataFixesOnCurrent(const QString& referenceScorePath,
                                                  const QString& targetPartId = QString(),
                                                  const QString& categories = QStringLiteral("rehearsal_mark,time_signature,key_signature,tempo,dynamics"),
                                                  bool tagRehearsalLayer = false,
                                                  bool inPlace = true);
    Q_INVOKABLE void runExportClickTrackMidiOnCurrent(int countInBars = 1,
                                                      bool compoundSubdivision = true,
                                                      bool expandRepeats = true);
    Q_INVOKABLE void runOptimizeMultirestsOnCurrent(int minRestBars = 2,
                                                    int maxChunkBars = 16,
                                                    bool markTacet = true,
                                                    bool inPlace = true);
    Q_INVOKABLE void runExtractExcerptOnCurrent(int startBar,
                                                int endBar,
                                                const QString& partIdsCsv = QString(),
                                                bool preserveMeasureNumbers = true,
                                                const QString& excerptTitle = QString(),
                                                int leadInBars = 0);
    Q_INVOKABLE void runExportLibraryManifestPdfOnCurrent(const QString& rosterPreset = QStringLiteral("classical_12_10_8_8_6"),
                                                          const QString& archiveCode = QString(),
                                                          const QString& conductor = QString());
    Q_INVOKABLE void runExportTourArchiveZipOnCurrent(const QString& rosterPreset = QStringLiteral("classical_12_10_8_8_6"),
                                                      const QString& archiveCode = QString(),
                                                      const QString& conductor = QString(),
                                                      bool optimizeMultirests = true);
    Q_INVOKABLE QString computePartbookAlignKey(const QStringList& filePaths,
                                                const QString& rosterPreset = QStringLiteral("classical_12_10_8_8_6")) const;
    Q_INVOKABLE void runPartbookAlign(const QStringList& filePaths,
                                      const QString& rosterPreset = QStringLiteral("classical_12_10_8_8_6"));
    Q_INVOKABLE void runPublishPartBooks(const QStringList& filePaths,
                                         const QString& paperPreset = QStringLiteral("b4"),
                                         const QString& rosterPreset = QStringLiteral("classical_12_10_8_8_6"),
                                         const QString& workTitle = QString(),
                                         const QString& composer = QString(),
                                         const QString& orchestraName = QString(),
                                         const QString& archiveCode = QString(),
                                         bool addCueNotes = false,
                                         bool imposeBooklets = true,
                                         bool engravePdf = false,
                                         bool continuousRehearsals = false,
                                         const QStringList& filterSeatKeys = QStringList());
    Q_INVOKABLE void runStripOmrUncertainOnCurrent(bool inPlace = true);
    Q_INVOKABLE void runStripSingleOmrUncertainOnCurrent(int checkIndex, bool inPlace = true);
    Q_INVOKABLE void runExportBookletPdfOnCurrent(const QString& preset = QStringLiteral("b4"), bool addFoldMarks = true);
    Q_INVOKABLE void dismissOnboarding();
    Q_INVOKABLE void runBatchProcessQueue(const QStringList& filePaths, const QString& task,
                                          const QString& preset = QStringLiteral("b4"),
                                          const QString& targetInstrument = QString(),
                                          const QString& partId = QStringLiteral("id:P1"),
                                          const QString& referenceScorePath = QString(),
                                          bool keylessBrass = false,
                                          bool preserveKeylessBrass = false,
                                          int startPageNumber = 1);
    Q_INVOKABLE void runMergeParts(const QStringList& filePaths, const QString& title, bool orchestralSort);
    Q_INVOKABLE void runJianpuFromCurrent(const QString& mode, int partIndex = 0);
    Q_INVOKABLE void exportJianpuPdf();
    Q_INVOKABLE void runJianpuToScore(const QString& jianpuText, const QString& title, int partIndex = 0);
    Q_INVOKABLE void loadTheoryDictionary();

    // Personal Handwritten Symbol Dictionary (instant local JSON persistence shared with OMR)
    Q_INVOKABLE void loadCustomSymbols();
    Q_INVOKABLE bool addCustomSymbol(const QString& rawLabel, const QString& canonical, const QString& zhMeaning,
                                     const QString& originStyle = QString());
    Q_INVOKABLE bool deleteCustomSymbol(const QString& entryId);

    // Modular In-App Extension & Model Center (Zero-PyTorch Tier 3 GGUF, Audiveris, Orchestral SF2)
    Q_INVOKABLE void refreshExtensionPacks();
    Q_INVOKABLE void openSoundFontsFolder();
    Q_INVOKABLE void refreshOmrProviderStatus();
    Q_INVOKABLE void warmupOmrProvider();
    Q_INVOKABLE void activateOmrLicense(const QString& endpoint, const QString& licenseKey);
    Q_INVOKABLE void clearOmrLicense();
    Q_INVOKABLE void refreshOmrBillingChannels();
    Q_INVOKABLE void startOmrPurchase(const QString& plan, const QString& channel,
                                      const QString& currency = QString(), const QString& endpoint = QString());
    Q_INVOKABLE void cancelOmrPurchase();
    Q_INVOKABLE void copyTextToClipboard(const QString& text);
    Q_INVOKABLE void installExtensionPack(const QString& packId);
    Q_INVOKABLE void cancelExtensionDownload();
    Q_INVOKABLE bool uninstallExtensionPack(const QString& packId);

    // GitHub Releases Updater (swy2018/graceful-melody)
    Q_INVOKABLE void checkForUpdates(const QString& channel = QStringLiteral("stable"));
    Q_INVOKABLE void startUpdateDownload();
    Q_INVOKABLE void cancelUpdateDownload();

signals:
    void scoreStateChanged();
    void scoreReplaced();
    void undoStateChanged();
    void recentScoresChanged();
    void statusBannerChanged();
    void appearanceChanged();
    void languageChanged();
    void playbackStateChanged();
    void shellStateChanged();
    void validationChanged();
    void sidecarStateChanged();
    void jianpuGenerated(const QString& text);
    void customSymbolsChanged();
    void diagnosticsNoticeChanged();
    void crashRecoveryChanged();
    void extensionsStateChanged();
    void updateStateChanged();

private:
    void invalidateScoreResults();
    void clearPendingReports();
    void runStripOmrUncertainImpl(bool inPlace, int singleCheckIndex);
    void startSplit(const QString& file, bool divisi, bool rests, bool pageTurns, bool addCueNotes, bool duplexPageTurns, bool currentSnapshot);
    void attachToCurrentNotation();
    void refreshScoreState(bool fullDomScan = true);
    void refreshUndoState();
    void setStatusBanner(const QString& msg, double latencyMs = 0.0);
    static void broadcastStateToAllInstances(const GracefulMelodyController* source);

    void trackRecentProject(bool record);
    void recordRecentScore(const QString& filePath, const QString& displayTitle = QString());
    bool ensureUserSoundFontDirRegistered();
    void batchExportSplitPartsAs(const QString& ext, const QString& labelZh, const QString& labelEn);
    QString userDataRoot() const;
    QString customSymbolsPath() const;
    QString recentScoresPath() const;
    QString recoveryDir() const;
    QString crashDumpsDir() const;
    void checkPendingCrashRecovery();
    bool saveCrashRecoverySnapshotNow();
    void clearCrashRecoverySnapshot();
    void scheduleRecoveryAutosave();

    bool parseMeasureRange(const QString& rangeText, int totalMeasures, int& outStart1, int& outEnd1) const;
    QString exportCurrentScoreTempXml() const;
    QString exportMasterScoreTempXml() const;
    QString findBundledRuntimeRoot() const;
    QString findRustBinary() const;
    QString findBundledDemoScore() const;
    QString findTheoryJsonPath() const;
    QString findI18nCatalogPath() const;
    QString userExportsDir() const;
    bool hasCliExternalOmr() const;
    bool ensureSidecarRunning(QString* outError = nullptr);
    static void stopSharedSidecar();
    static void bumpScanSessionToken();
    static void cancelAllOmrRefreshes();
    QString sidecarBaseUrl() const;
    void pollOmrJobStatus();
    void pollActiveBillingOrder();
    QString formatBarLabel(int barNo, bool shortForm) const;
    bool applyMusicXmlBytesInPlace(const QByteArray& xmlBytes, const QString& actionLabel,
                                   bool pushUndo = true, int restoreMeasurePos = -1, int restoreStaffIdx = -1,
                                   const QList<QPair<int, QVariant>>& removedScanChecks = {},
                                   bool hasScanChecks = false, quint64 scanSessionToken = 0);
    void updateActiveScanHighlight(bool syncPage = true);
    void runRustRehearsalCountAsync();
    void downloadComparePageUrls(const QStringList& relUrls);
    void downloadSidecarArtifactAndOpen(const QString& relUrl, const QString& saveName, bool openInCanvas,
                                        int expectedRevision = -1, bool applyInPlace = false,
                                        const QString& inPlaceLabel = QString());
    void postScoreTransformInPlace(const QString& apiPath,
                                   const QList<QPair<QString, QString>>& fields,
                                   const QString& busyMsgZh,
                                   const QString& busyMsgEn,
                                   const QString& outPrefix,
                                   std::function<QString(const QJsonObject&)> makeUndoLabel,
                                   bool inPlace);
    void fetchExtensionManifestAndInstall(const QString& packId);
    void startExtensionDownloadUrl(const QString& packId, const QString& urlStr, const QString& sha256Url,
                                   qint64 expectedSize, const QString& installDir, bool isZip);
    void fetchExpectedSha256AndLaunchInstaller(const QString& installerPath, const QString& sha256Url);
    void launchInstallerDetached(const QString& installerPath);
    struct ResolvedOmrProvider {
        QString endpoint;
        QString origin;
        QString baseUrl;
        QString redactedEndpoint;
        QString licenseKey;
        QString clientId;
        QString configError;
    };
    ResolvedOmrProvider resolveActiveOmrProvider(bool createClientIdIfMissing = false) const;
    void hydrateCachedOmrProviderStatus();
    void saveOmrStatusCache(const QVariantMap& status, const ResolvedOmrProvider& resolved) const;
    void clearOmrStatusCache() const;
    void startSingleStreamUpdateDownload(const QString& urlStr, const QString& shaUrl, qint64 expectedSize, int sessionId);
    void startParallelUpdateDownload(const QString& canonicalUrl, const QString& resolvedUrl, const QString& shaUrl,
                                     qint64 totalSize, int sessionId);
    void pumpUpdateChunkDownloads(int sessionId);
    void saveUpdateResumeMeta() const;
    void abortActiveUpdateReplies();
    void maybeScheduleSelfTest();
    void runNativeSelfTest(const QString& outDir);

    bool m_inited = false;
    bool m_hasScore = false;
    bool m_isNoteInput = false;
    bool m_scoreModified = false;
    bool m_isConcertPitch = false;
    QString m_scoreTitle;
    int m_measureCount = 0;
    // One entry per actual measure, even when the printed numbering restarts.
    QList<int> m_barNumbers;
    int m_currentMeasure = 1;
    int m_currentMeasurePos = 1;
    int m_currentStaffIndex = 0;
    int m_selectedStartBar = 0;
    int m_selectedEndBar = 0;
    bool m_canUndo = false;
    bool m_canRedo = false;
    bool m_nativeCanUndo = false;
    bool m_nativeCanRedo = false;
    bool m_preferControllerUndo = false;
    bool m_preferControllerRedo = false;
    QString m_undoActionName;
    QString m_redoActionName;
    QVariantList m_partsList;
    QVariantList m_rehearsalMarks;
    QVariantList m_recentScores;
    double m_lastEditLatencyMs = 0.0;
    QString m_statusBanner;

    bool m_rustValidating = false;
    bool m_validationPassed = true;
    int m_validationErrors = 0;
    int m_validationWarnings = 0;
    double m_rustElapsedMs = 0.0;
    QString m_validationSummary;
    QVariantList m_validationIssues;

    QPointer<QProcess> m_rustRehProc;
    QString m_rustRehTempXml;
    QPointer<QProcess> m_rustCheckProc;
    QString m_rustCheckTempXml;
    QPointer<QProcess> m_batchExportProc;
    QString m_batchExportJobFile;
    const void* m_cachedDomScorePtr = nullptr;
    int m_cachedDomMeasureCount = 0;
    size_t m_cachedDomPartCount = 0;
    size_t m_cachedDomStaffCount = 0;
    int m_cachedDomRevision = -1;
    int m_cachedDomNotationToken = -1;
    int m_cachedDomUndoIdx = -2;
    QProcess* m_sidecarProc = nullptr;
    int m_sidecarPort = 18865;
    QNetworkAccessManager* m_nam = nullptr;
    bool m_sidecarBusy = false;
    int m_omrProgress = 0;
    bool m_omrPollPending = false;
    int m_omrPollErrors = 0;
    QString m_omrActiveJobId;
    QTimer* m_omrPollTimer = nullptr;
    QString m_sidecarMessage;
    QString m_sidecarError;
    QString m_lastOmrOutputPath;
    QString m_lastOmrSummary;
    QString m_omrInputFilePath;
    bool m_cueAllowClef = true;
    // U01: Default unpitched percussion cues OFF (opt-in) because MuseScore 4 drumkit maps collapse pitched notes unless opted in!
    bool m_cueIncludePercussion = false;
    QString m_omrPreviewImagePath;
    QVariantList m_omrComparePages;
    QVariantList m_omrPageStarts;
    QVariantList m_scanChecks;
    QVariantList m_omrMeasureConfidence;
    QVariantList m_omrMeasureBboxes;
    QVariantMap m_activeScanHighlight;
    double m_omrOverallConfidence = -1.0;
    QVariantMap m_errataReport;
    QVariantMap m_consistencyAudit;
    QVariantMap m_pendingConsistencyAudit;
    QVariantMap m_instrumentationReport;
    QVariantMap m_readinessReport;
    QVariantMap m_pendingReadinessReport;
    QVariantMap m_hygieneReport;
    QVariantMap m_pendingHygieneReport;
    QVariantMap m_bowingTemplateReport;
    QVariantMap m_pendingBowingTemplateReport;
    QVariantMap m_percussionReport;
    QVariantMap m_conductorRoadmapReport;
    QVariantMap m_bowingAuditReport;
    QVariantMap m_pendingBowingAuditReport;
    QVariantMap m_enharmonicReport;
    QVariantMap m_pendingEnharmonicReport;
    QVariantMap m_playabilityReport;
    QVariantMap m_pendingPlayabilityReport;
    QVariantMap m_backpropReport;
    QVariantMap m_pendingBackpropReport;
    QVariantMap m_concertProgramReport;
    QVariantMap m_doublingMuteReport;
    QVariantMap m_pendingDoublingMuteReport;
    QVariantMap m_errataFixReport;
    QVariantMap m_pendingErrataFixReport;
    QVariantMap m_clickTrackReport;
    QVariantMap m_multirestReport;
    QVariantMap m_pendingMultirestReport;
    bool m_pendingClearUncertainChecks = false;
    QVariantMap m_pendingClearSingleUncertainCheck;
    QString m_pendingCopyReviewJobId;
    QVariantMap m_pendingCopyReviewManifest;
    const void* m_attachedProjectPtr = nullptr;
    QString m_attachedProjectPath;
    bool m_pendingNativeUndoRedo = false;
    QVariantMap m_excerptReport;
    QVariantMap m_tourArchiveReport;
    QVariantMap m_partbookReport;
    QVariantMap m_partbookAlignPlan;
    QVariantMap m_batchQueueResult;
    int m_rehearsalLayerCount = -1;
    int m_omrOriginalMeasureCount = 0;
    int m_omrComparePageIndex = 0;
    bool m_preferSaveAsCopy = false;
    QVariantList m_splitPartItems;
    QString m_splitPartsDir;
    bool m_splitFromCurrent = false;
    QString m_lastMergeOutputPath;
    QString m_jianpuPreviewPath;
    QString m_lastJianpuPdfPath;
    QString m_jianpuText;
    int m_jianpuGeneration = 0;
    int m_scoreRevision = 0;
    int m_notationViewToken = 0;
    QString m_compareBatch;
    QVariantList m_theoryTerms;
    QVariantList m_customSymbols;
    QString m_lastDiagnosticsNotice;

    bool m_hasCrashRecovery = false;
    QString m_crashRecoveryTitle;
    QString m_crashRecoveryTime;
    QString m_crashRecoveryFile;
    QTimer* m_autosaveTimer = nullptr;
    QTimer* m_autosaveDebounce = nullptr;
    bool m_autosaveDeferred = false;

    int m_activeMode = 0; // 0=精修, 1=识谱, 2=拆合, 3=简谱, 4=符号
    bool m_showClassicMenu = false;
    bool m_showAboutModal = false;
    bool m_showExtensionsModal = false;
    bool m_showOmrCompare = false;
    bool m_showHistoryTab = false;
    bool m_studioPanelVisible = true;
    bool m_showOnboardingModal = false;
    bool loadOnboardingDismissed() const;

    // Extension Center state
    QVariantList m_extensionPacks;
    bool m_handwrittenGgufReady = false;
    bool m_audiverisReady = false;
    bool m_externalOmrReady = false;
    QVariantMap m_omrProviderStatus;
    QVariantList m_omrBillingChannels;
    QVariantMap m_activeBillingOrder;
    QString m_activeOrderId;
    QString m_activeOrderToken;
    QString m_activeOrderEndpoint;
    QString m_lastPurchasedKey;
    bool m_lastPurchasedActivated = false;
    int m_billingReqSeq = 0;
    int m_billingPollErrors = 0;
    bool m_billingPollPending = false;
    bool m_billingCreatingOrder = false;
    QTimer* m_billingPollTimer = nullptr;
    QPointer<QNetworkReply> m_billingChannelsReply;
    QPointer<QNetworkReply> m_billingOrderReply;
    QPointer<QNetworkReply> m_billingPollReply;
    int m_omrProviderReqSeq = 0;
    int m_omrRefreshSeq = 0;
    bool m_omrProviderRefreshing = false;
    bool m_omrLicenseBusy = false;
    QPointer<QNetworkReply> m_omrProviderReply;
    QPointer<QNetworkReply> m_omrLicenseReply;
    bool m_downloadingExtension = false;
    QString m_activeExtensionId;
    QVariantMap m_extensionProgress;
    QNetworkReply* m_extManifestReply = nullptr;
    QNetworkReply* m_extReply = nullptr;
    bool m_extCancelRequested = false;
    QFile* m_extFile = nullptr;
    QString m_extDownloadPath;
    QElapsedTimer m_extTimer;

    // App Updater state
    struct UpdateChunk {
        int index = 0;
        qint64 start = 0;
        qint64 end = 0;
        int attempts = 0;
    };
    bool m_checkingUpdate = false;
    bool m_downloadingUpdate = false;
    bool m_downloadParallelActive = false;
    bool m_downloadCancelRequested = false;
    int m_downloadSessionId = 0;
    QVariantMap m_updateInfo;
    QVariantMap m_downloadProgress;
    QNetworkReply* m_downloadReply = nullptr;
    QFile* m_downloadFile = nullptr;
    QString m_downloadTargetPath;
    QString m_downloadPartPath;
    QString m_downloadMetaPath;
    QString m_downloadCanonicalUrl;
    QString m_downloadEffectiveUrl;
    QString m_downloadShaUrl;
    qint64 m_downloadTotalBytes = 0;
    qint64 m_downloadChunkSize = 0;
    qint64 m_downloadCompletedBytes = 0;
    qint64 m_downloadSessionStartBytes = 0;
    QSet<int> m_downloadCompletedChunks;
    QList<UpdateChunk> m_downloadPendingChunks;
    QHash<QNetworkReply*, UpdateChunk> m_downloadActiveChunks;
    QHash<QNetworkReply*, qint64> m_downloadChunkReceived;
    QElapsedTimer m_downloadTimer;
    qint64 m_downloadLastEmitMs = -1000;
};

} // namespace mu::appshell
