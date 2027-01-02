/*
 * SPDX-License-Identifier: GPL-3.0-only
 * 丝竹雅韵 (Graceful Melody) — Shared Internal Helpers for Split Controller TUs
 * Safe for both standard and CMake Unity builds (singletons defined once in gracefulmelodycontroller.cpp).
 */
#pragma once

#include "gracefulmelodycontroller.h"

#include <QApplication>
#include <QClipboard>
#include <QCoreApplication>
#include <QCryptographicHash>
#include <QDateTime>
#include <QDesktopServices>
#include <QDir>
#include <QDragEnterEvent>
#include <QDragLeaveEvent>
#include <QDragMoveEvent>
#include <QDropEvent>
#include <QElapsedTimer>
#include <QEventLoop>
#include <QFile>
#include <QFileDialog>
#include <QFileInfo>
#include <QGuiApplication>
#include <QHostAddress>
#include <QHttpMultiPart>
#include <QImage>
#include <QInputMethodEvent>
#include <QJSValue>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLineEdit>
#include <QMimeData>
#include <QMouseEvent>
#include <QNetworkReply>
#include <QNetworkRequest>
#include <QPainter>
#include <QPointer>
#include <QProcess>
#include <QQuickItem>
#include <QQuickWindow>
#include <QRegularExpression>
#include <QTextOption>
#include <QSaveFile>
#include <QScopedValueRollback>
#include <QSet>
#include <QStandardPaths>
#include <QSysInfo>
#include <QTcpServer>
#include <QTcpSocket>
#include <QTemporaryDir>
#include <QThread>
#include <QTimer>
#include <QUrl>
#include <QUrlQuery>
#include <QUuid>
#include <QXmlStreamReader>

#ifdef Q_OS_WIN
#include <io.h>
#include <sys/locking.h>
#else
#include <sys/file.h>
#endif

#include "appshelltypes.h"
#include "global/io/buffer.h"
#include "global/io/file.h"
#include "global/types/translatablestring.h"
#include "notation/inotation.h"
#include "notation/inotationelements.h"
#include "notation/inotationinteraction.h"
#include "notation/inotationparts.h"
#include "notation/inotationstyle.h"
#include "notation/internal/inotationundostack.h"
#include "project/inotationproject.h"
#include "project/inotationwriter.h"

#include "engraving/dom/chord.h"
#include "engraving/dom/clef.h"
#include "engraving/dom/dynamic.h"
#include "engraving/dom/factory.h"
#include "engraving/dom/measure.h"
#include "engraving/dom/note.h"
#include "engraving/dom/part.h"
#include "engraving/dom/rehearsalmark.h"
#include "engraving/dom/score.h"
#include "engraving/dom/segment.h"
#include "engraving/dom/staff.h"
#include "engraving/dom/stafftext.h"
#include "engraving/dom/system.h"
#include "engraving/editing/transpose.h"
#include "engraving/editing/undo.h"
#include "engraving/types/types.h"

#include "log.h"

namespace mu::appshell::gm_internal {

inline constexpr const char* GITHUB_REPO = "swy2018/graceful-melody";
inline constexpr const char* GITHUB_RELEASES_API = "https://api.github.com/repos/swy2018/graceful-melody/releases";
inline constexpr const char* GITHUB_EXTENSIONS_API = "https://api.github.com/repos/swy2018/graceful-melody-site/releases/tags/extensions-v1";
inline constexpr const char* GITHUB_RELEASES_WEB = "https://github.com/swy2018/graceful-melody/releases";
inline constexpr const char* CURRENT_APP_VERSION = "1.0.0-beta4";

inline QString expectedPlatformInstallerName(const QString& cleanVersion)
{
    QString ver = cleanVersion.trimmed();
    if (ver.startsWith(QLatin1Char('v'), Qt::CaseInsensitive)) {
        ver.remove(0, 1);
    }
#ifdef Q_OS_WIN
    return QStringLiteral("GracefulMelody-%1-Setup-x64.exe").arg(ver);
#elif defined(Q_OS_MAC)
    const QString arch = QSysInfo::currentCpuArchitecture().toLower();
    const QString macArch = (arch.contains(QStringLiteral("x86_64")) || arch.contains(QStringLiteral("amd64")))
                                ? QStringLiteral("x86_64")
                                : QStringLiteral("arm64");
    return QStringLiteral("GracefulMelody-%1-macOS-%2.dmg").arg(ver, macArch);
#else
    return QStringLiteral("GracefulMelody-%1-Linux-x64.AppImage").arg(ver);
#endif
}

inline QString normalizeSupportedLangCode(const QString& raw)
{
    const QString low = raw.trimmed().toLower().replace(QLatin1Char('-'), QLatin1Char('_'));
    if (low.isEmpty() || low == QStringLiteral("system") || low == QStringLiteral("zh")
        || low == QStringLiteral("zh_cn") || low == QStringLiteral("zh_hans") || low == QStringLiteral("zh_sg")) {
        return QStringLiteral("zh_CN");
    }
    if (low == QStringLiteral("zh_tw") || low == QStringLiteral("zh_hk") || low == QStringLiteral("zh_hant")) {
        return QStringLiteral("zh_TW");
    }
    if (low == QStringLiteral("en") || low.startsWith(QStringLiteral("en_"))) return QStringLiteral("en");
    if (low == QStringLiteral("ja") || low.startsWith(QStringLiteral("ja_"))) return QStringLiteral("ja");
    if (low == QStringLiteral("ko") || low.startsWith(QStringLiteral("ko_"))) return QStringLiteral("ko");
    if (low == QStringLiteral("fr") || low.startsWith(QStringLiteral("fr_"))) return QStringLiteral("fr");
    if (low == QStringLiteral("de") || low.startsWith(QStringLiteral("de_"))) return QStringLiteral("de");
    if (low == QStringLiteral("it") || low.startsWith(QStringLiteral("it_"))) return QStringLiteral("it");
    if (low == QStringLiteral("es") || low.startsWith(QStringLiteral("es_"))) return QStringLiteral("es");
    if (low == QStringLiteral("ru") || low.startsWith(QStringLiteral("ru_"))) return QStringLiteral("ru");
    return QStringLiteral("en");
}

struct SharedI18nCatalog {
    bool loaded = false;
    QString loadedPath;
    QHash<QString, QHash<QString, QString>> tables; // langCode -> (key -> localized)
};

SharedI18nCatalog& sharedI18nCatalog();

struct InPlaceUndoSnapshot {
    QByteArray compressedXml; // zlib-compressed MusicXML via qCompress (empty for session-only scanChecks transactions)
    QString label;
    int measurePos = 1;
    int staffIdx = 0;
    QList<QPair<int, QVariant>> removedScanChecks; // B12-R3-02: exact removed-check delta (never full-list overwrite!)
    bool hasScanChecks = false;
    quint64 scanSessionToken = 0;
    int nativeStateIdx = -1; // B12-08: MuseScore INotationUndoStack::currentStateIndex() at push time for LIFO interleaving
    QPointer<GracefulMelodyController> scanOwner; // Multi-instance safe owner of m_scanChecks
};

inline constexpr int kMaxInPlaceUndoSteps = 15;
inline constexpr qint64 kMaxInPlaceUndoCompressedBytes = 32LL * 1024LL * 1024LL; // 32 MB compressed (~500 MB XML)

// Shared single sidecar process & port across all GracefulMelodyController QML instances
struct SharedSidecarState {
    QPointer<QProcess> proc;
    int port = 18865;
    QString session;
    bool quitHookInstalled = false;
};

// Singletons defined ONCE in gracefulmelodycontroller.cpp (prevents multi-TU / Unity duplication)
QList<InPlaceUndoSnapshot>& sharedInPlaceUndo();
QList<InPlaceUndoSnapshot>& sharedInPlaceRedo();
bool& sharedInPlaceReloading();
bool& sharedInNativeUndoRedo();
int& sharedLastNativeIdx();
quint64& sharedScanSessionToken();
const void*& sharedRehearsalScanScore();
int& sharedRehearsalScanRev();
int& sharedScoreRevision();
SharedSidecarState& sharedSidecar();
QList<GracefulMelodyController*>& activeInstances();
QPointer<GracefulMelodyController>& sharedSidecarBusyOwner();

inline qint64 sumCompressedBytes(const QList<InPlaceUndoSnapshot>& stack)
{
    qint64 total = 0;
    for (const auto& item : stack) total += item.compressedXml.size();
    return total;
}

inline bool readableScoreXml(const QByteArray& bytes)
{
    QXmlStreamReader xml(bytes);
    if (!xml.readNextStartElement() || xml.name() != QLatin1String("score-partwise")) return false;
    bool part = false;
    bool measure = false;
    while (!xml.atEnd()) {
        if (xml.readNext() != QXmlStreamReader::StartElement) continue;
        if (xml.name() == QLatin1String("part")) part = true;
        if (xml.name() == QLatin1String("measure")) measure = true;
    }
    return !xml.hasError() && part && measure;
}

// B12-07: Shared part resolver (exact parity between locateScanCheck & single-pin confirm).
// Normalizes MuseScore's MusicXML accidental glyphs (♭/♯/♮ <-> b/#/n) so orchestral parts like
// "Horn in Bb" keep resolving cleanly after in-place round-trips export "Horn in B♭".
inline QString normalizePartNameKey(QString s)
{
    s = s.simplified();
    s.replace(QChar(0x266D), QLatin1Char('b'));
    s.replace(QChar(0x266F), QLatin1Char('#'));
    s.replace(QChar(0x266E), QLatin1Char('n'));
    return s.toCaseFolded();
}

inline int resolveLiveScorePartIndex(mu::engraving::Score* liveScore, int origPartIdx, const QString& origPartName)
{
    if (!liveScore || liveScore->parts().empty()) return -1;
    const QString wantKey = normalizePartNameKey(origPartName);
    auto matchesAt = [&](int idx) -> bool {
        if (idx < 0 || size_t(idx) >= liveScore->parts().size() || !liveScore->parts()[idx]) return false;
        const QString liveKey = normalizePartNameKey(liveScore->parts()[idx]->partName().toQString());
        return !liveKey.isEmpty() && liveKey == wantKey;
    };
    if (origPartIdx >= 0 && size_t(origPartIdx) < liveScore->parts().size()
        && (wantKey.isEmpty() || matchesAt(origPartIdx))) {
        return origPartIdx;
    }
    if (!wantKey.isEmpty()) {
        int uniqueIdx = -1;
        int hits = 0;
        for (size_t i = 0; i < liveScore->parts().size(); ++i) {
            if (matchesAt(int(i))) {
                uniqueIdx = int(i);
                ++hits;
            }
        }
        if (hits == 1) return uniqueIdx;
    }
    return -1;
}

inline bool sameScanCheckItem(const QVariantMap& a, const QVariantMap& b)
{
    const bool ha = a.contains(QStringLiteral("pin")) && !a.value(QStringLiteral("pin")).toMap().isEmpty();
    const bool hb = b.contains(QStringLiteral("pin")) && !b.value(QStringLiteral("pin")).toMap().isEmpty();
    if (ha != hb) return false;
    if (ha) {
        const QVariantMap pa = a.value(QStringLiteral("pin")).toMap();
        const QVariantMap pb = b.value(QStringLiteral("pin")).toMap();
        if (pa.value(QStringLiteral("page")).toLongLong() != pb.value(QStringLiteral("page")).toLongLong()
            || pa.value(QStringLiteral("x")).toDouble() != pb.value(QStringLiteral("x")).toDouble()
            || pa.value(QStringLiteral("y")).toDouble() != pb.value(QStringLiteral("y")).toDouble()) {
            return false;
        }
    }
    return a.value(QStringLiteral("kind")).toString() == b.value(QStringLiteral("kind")).toString()
        && a.value(QStringLiteral("bar")).toInt() == b.value(QStringLiteral("bar")).toInt()
        && a.value(QStringLiteral("bar_position")).toInt() == b.value(QStringLiteral("bar_position")).toInt()
        && a.value(QStringLiteral("part_index")).toInt() == b.value(QStringLiteral("part_index")).toInt()
        && a.value(QStringLiteral("part_name")).toString() == b.value(QStringLiteral("part_name")).toString()
        && a.value(QStringLiteral("voice")).toString() == b.value(QStringLiteral("voice")).toString()
        && a.value(QStringLiteral("detail")).toString() == b.value(QStringLiteral("detail")).toString()
        && a.value(QStringLiteral("marker")).toString() == b.value(QStringLiteral("marker")).toString();
}

// B12-R4-02: Shared bar resolver (exact parity between locateScanCheck & single-pin confirm).
// Parses BOTH `bar` and `bar_position` strictly as positive integers and aborts (-1) on explicit conflict!
inline int resolveScanCheckBar(const QVariantMap& checkMap)
{
    auto parseStrictPosInt = [](const QVariant& v, int& out) -> bool {
        if (!v.isValid() || v.isNull()) return false;
        const int tid = v.typeId();
        if (tid == QMetaType::Bool) return false;
        if (tid == QMetaType::Int || tid == QMetaType::LongLong || tid == QMetaType::UInt || tid == QMetaType::ULongLong) {
            bool ok = false;
            const qint64 n = v.toLongLong(&ok);
            if (!ok || n < 1 || n > 1000000) return false;
            out = static_cast<int>(n);
            return true;
        }
        if (tid == QMetaType::Double) {
            const double d = v.toDouble();
            if (!std::isfinite(d) || std::floor(d) != d || d < 1.0 || d > 1000000.0) return false;
            out = static_cast<int>(d);
            return true;
        }
        return false;
    };
    const bool hasBar = checkMap.contains(QStringLiteral("bar"));
    const bool hasBarPos = checkMap.contains(QStringLiteral("bar_position"));
    int barVal = -1;
    int barPosVal = -1;
    if (hasBar && !parseStrictPosInt(checkMap.value(QStringLiteral("bar")), barVal)) return -1;
    if (hasBarPos && !parseStrictPosInt(checkMap.value(QStringLiteral("bar_position")), barPosVal)) return -1;
    if (hasBar && hasBarPos) {
        return (barVal == barPosVal) ? barVal : -1;
    }
    if (hasBarPos) return barPosVal;
    if (hasBar) return barVal;
    return -1;
}

// B12-12: Explicit XML snapshot builder — UNCONDITIONALLY requires valid complete XML & lossless zlib!
// Never silently degrades an empty/failed XML export into a session-only transaction!
inline bool buildInPlaceXmlSnapshot(InPlaceUndoSnapshot& out, const QByteArray& rawXml,
                                    const QString& label, int measurePos, int staffIdx,
                                    const QList<QPair<int, QVariant>>& removedScanChecks = {},
                                    bool hasScanChecks = false, quint64 scanSessionToken = 0,
                                    GracefulMelodyController* scanOwner = nullptr)
{
    if (rawXml.isEmpty() || !readableScoreXml(rawXml)) return false;
    const QByteArray packed = qCompress(rawXml, 5);
    if (packed.isEmpty() || qUncompress(packed) != rawXml) return false;
    out = InPlaceUndoSnapshot{
        packed, label, measurePos, staffIdx,
        removedScanChecks, hasScanChecks, scanSessionToken, -1, scanOwner
    };
    return true;
}

// B12-12: Explicit session-only check snapshot builder (used ONLY for zero-XML check confirmations).
inline bool buildSessionChecksSnapshot(InPlaceUndoSnapshot& out,
                                       const QString& label, int measurePos, int staffIdx,
                                       const QList<QPair<int, QVariant>>& removedScanChecks,
                                       quint64 scanSessionToken, int nativeStateIdx,
                                       GracefulMelodyController* scanOwner = nullptr)
{
    if (removedScanChecks.isEmpty()) return false;
    out = InPlaceUndoSnapshot{
        QByteArray(), label, measurePos, staffIdx,
        removedScanChecks, true, scanSessionToken, nativeStateIdx, scanOwner
    };
    return true;
}

inline void appendInPlaceSnapshot(QList<InPlaceUndoSnapshot>& stack, InPlaceUndoSnapshot snap)
{
    stack.append(std::move(snap));
    while (stack.size() > kMaxInPlaceUndoSteps
           || (stack.size() > 1 && sumCompressedBytes(stack) > kMaxInPlaceUndoCompressedBytes)) {
        stack.removeFirst();
    }
}

inline QByteArray unpackInPlaceSnapshot(const InPlaceUndoSnapshot& snap)
{
    return snap.compressedXml.isEmpty() ? QByteArray() : qUncompress(snap.compressedXml);
}

inline bool completeScorePdf(const QByteArray& bytes)
{
    return bytes.startsWith("%PDF-") && bytes.right(1024).trimmed().endsWith("%%EOF");
}

inline bool pdfDestination(const QString& path)
{
    return QFileInfo(path).suffix().compare(QStringLiteral("pdf"), Qt::CaseInsensitive) == 0;
}

inline bool writeAtomic(const QString& path, const QByteArray& bytes, QString* outError = nullptr)
{
    if (bytes.isEmpty()) {
        if (outError) *outError = QStringLiteral("Empty payload");
        return false;
    }
    const QFileInfo fi(path);
    if (fi.exists() && !fi.isWritable()) {
        if (outError) *outError = QStringLiteral("READ_ONLY");
        return false;
    }
    static constexpr int kBackoffMs[] = { 40, 100, 200 };
    for (int attempt = 0; attempt <= 3; ++attempt) {
        QSaveFile file(path);
        if (file.open(QIODevice::WriteOnly) && file.write(bytes) == bytes.size() && file.commit()) {
            return true;
        }
        if (outError) *outError = file.errorString();
        if (attempt < 3) {
            QThread::msleep(kBackoffMs[attempt]);
        }
    }
    return false;
}

inline QRect clampGeometryToScreensForQa(const QRect& winRect, const QList<QRect>& availRects, const QRect& primaryAvail)
{
    if (availRects.isEmpty() || !primaryAvail.isValid()) return winRect;
    for (const QRect& sr : availRects) {
        const QRect inter = winRect.intersected(sr);
        const bool titleVisible = winRect.top() >= sr.top() - 8 && winRect.top() <= sr.bottom() - 32;
        if (inter.width() >= 120 && inter.height() >= 60 && titleVisible
            && winRect.width() <= sr.width() && winRect.height() <= sr.height()) {
            return winRect;
        }
    }
    QRect target = primaryAvail;
    int bestArea = -1;
    for (const QRect& sr : availRects) {
        const QRect inter = winRect.intersected(sr);
        const int area = inter.isValid() ? (inter.width() * inter.height()) : 0;
        if (area > bestArea) {
            bestArea = area;
            target = sr;
        }
    }
    const int w = std::clamp(winRect.width(), std::min(640, target.width()), target.width());
    const int h = std::clamp(winRect.height(), std::min(480, target.height()), target.height());
    const int x = std::clamp(winRect.x(), target.left(), std::max(target.left(), target.right() - w + 1));
    const int y = std::clamp(winRect.y(), target.top(), std::max(target.top(), target.bottom() - h + 1));
    return QRect(x, y, w, h);
}

// Same lock as SymbolDictionary._writer. The JSON file itself is replaced
// atomically, so lock a stable sibling for the entire write transaction.
inline bool tryProfileLock(QFile& lock)
{
    if (!lock.open(QIODevice::ReadWrite) || lock.handle() < 0) return false;
#ifdef Q_OS_WIN
    return ::_locking(lock.handle(), _LK_NBLCK, 1) == 0;
#else
    return ::flock(lock.handle(), LOCK_EX | LOCK_NB) == 0;
#endif
}

inline bool readDictionary(const QString& path, QJsonObject& root)
{
    QFile file(path);
    if (!file.open(QIODevice::ReadOnly)) {
        if (file.exists() || QFileInfo(path).isSymLink()) return false;
        root["schema_version"] = QStringLiteral("1.0.0");
        root["entries"] = QJsonArray();
        return true;
    }
    const auto doc = QJsonDocument::fromJson(file.readAll());
    if (file.error() != QFileDevice::NoError || !doc.isObject()) return false;
    root = doc.object();
    if (!root.value("entries").isArray()) return false;
    QSet<QString> ids;
    for (const auto& row : root.value("entries").toArray()) {
        const auto entry = row.toObject();
        const QString id = entry.value("id").toString().trimmed();
        if (id.isEmpty() || ids.contains(id)
            || entry.value("raw_label").toString().trimmed().isEmpty()
            || entry.value("canonical").toString().trimmed().isEmpty()
            || (entry.contains("zh_meaning") && !entry.value("zh_meaning").isString())
            || (entry.contains("origin_style") && !entry.value("origin_style").isString())
            || (entry.contains("crop_path") && !entry.value("crop_path").isNull() && !entry.value("crop_path").isString())) {
            return false;
        }
        ids.insert(id);
    }
    return true;
}

inline QByteArray appUserAgent()
{
    return QByteArray("GracefulMelody/") + CURRENT_APP_VERSION;
}

// Multipart parsers consume the plain filename parameter. Preserve UTF-8 bytes.
inline QByteArray makeFileDisposition(const QString& fieldName, const QString& filePath)
{
    QString name = QFileInfo(filePath).fileName();
    name.replace(QRegularExpression(QStringLiteral("[\\x00-\\x1f\\x7f\"\\\\]")), QStringLiteral("_"));
    if (name.isEmpty()) name = QStringLiteral("upload.bin");
    return QStringLiteral("form-data; name=\"%1\"; filename=\"%2\"").arg(fieldName, name).toUtf8();
}

struct SemVer {
    int major = 0;
    int minor = 0;
    int patch = 0;
    int rank = 3; // 3=stable, 2=rc, 1=beta, 0=alpha
    int preNum = 0;
    bool valid = false;

    bool operator>(const SemVer& o) const
    {
        if (major != o.major) return major > o.major;
        if (minor != o.minor) return minor > o.minor;
        if (patch != o.patch) return patch > o.patch;
        if (rank != o.rank) return rank > o.rank;
        return preNum > o.preNum;
    }
};

inline SemVer parseSemVer(const QString& tag)
{
    static const QRegularExpression re(
        QStringLiteral("^[vV]?(\\d+)\\.(\\d+)\\.(\\d+)(?:-(?:(beta|alpha|rc)\\.?(\\d+)?|([0-9A-Za-z.-]+)))?$"));
    const QRegularExpressionMatch m = re.match(tag.trimmed());
    SemVer v;
    if (!m.hasMatch()) {
        return v;
    }
    v.valid = true;
    v.major = m.captured(1).toInt();
    v.minor = m.captured(2).toInt();
    v.patch = m.captured(3).toInt();
    const QString preKind = m.captured(4).toLower();
    const QString otherPre = m.captured(6);
    if (preKind.isEmpty() && otherPre.isEmpty()) {
        v.rank = 3;
        v.preNum = 0;
    } else {
        if (preKind == QStringLiteral("rc")) v.rank = 2;
        else if (preKind == QStringLiteral("beta")) v.rank = 1;
        else v.rank = 0;
        v.preNum = m.captured(5).toInt();
    }
    return v;
}

inline mu::engraving::ClefType parseClefKey(const QString& clefKey)
{
    using mu::engraving::ClefType;
    const QString k = clefKey.trimmed().toLower();
    if (k == QStringLiteral("treble") || k == QStringLiteral("g2") || k == QStringLiteral("g")) {
        return ClefType::G;
    }
    if (k == QStringLiteral("alto") || k == QStringLiteral("c3")) {
        return ClefType::C3;
    }
    if (k == QStringLiteral("bass") || k == QStringLiteral("f4") || k == QStringLiteral("f")) {
        return ClefType::F;
    }
    if (k == QStringLiteral("tenor") || k == QStringLiteral("c4")) {
        return ClefType::C4;
    }
    if (k == QStringLiteral("treble_8va") || k == QStringLiteral("g8va")) {
        return ClefType::G8_VA;
    }
    if (k == QStringLiteral("treble_8vb") || k == QStringLiteral("g8vb")) {
        return ClefType::G8_VB;
    }
    return ClefType::INVALID;
}

// Maps music21 / studio interval strings to MuseScore Interval::allIntervals index + direction.
inline bool parseIntervalSpec(const QString& raw, mu::engraving::TransposeDirection& outDir, int& outIndex)
{
    using mu::engraving::TransposeDirection;
    QString s = raw.trimmed();
    if (s.isEmpty()) {
        return false;
    }
    outDir = TransposeDirection::UP;
    if (s.startsWith(QLatin1Char('-'))) {
        outDir = TransposeDirection::DOWN;
        s = s.mid(1).trimmed();
    } else if (s.startsWith(QLatin1Char('+'))) {
        s = s.mid(1).trimmed();
    }

    static const QHash<QString, int> kMap = {
        { QStringLiteral("P1"), 0 },  { QStringLiteral("A1"), 1 },  { QStringLiteral("d2"), 2 },
        { QStringLiteral("m2"), 3 },  { QStringLiteral("M2"), 4 },  { QStringLiteral("A2"), 5 },
        { QStringLiteral("d3"), 6 },  { QStringLiteral("m3"), 7 },  { QStringLiteral("M3"), 8 },
        { QStringLiteral("A3"), 9 },  { QStringLiteral("d4"), 10 }, { QStringLiteral("P4"), 11 },
        { QStringLiteral("A4"), 12 }, { QStringLiteral("d5"), 13 }, { QStringLiteral("P5"), 14 },
        { QStringLiteral("A5"), 15 }, { QStringLiteral("d6"), 16 }, { QStringLiteral("m6"), 17 },
        { QStringLiteral("M6"), 18 }, { QStringLiteral("A6"), 19 }, { QStringLiteral("d7"), 20 },
        { QStringLiteral("m7"), 21 }, { QStringLiteral("M7"), 22 }, { QStringLiteral("A7"), 23 },
        { QStringLiteral("d8"), 24 }, { QStringLiteral("P8"), 25 },
    };

    auto it = kMap.find(s);
    if (it != kMap.end()) {
        outIndex = it.value();
        return true;
    }
    const QString up = s.toUpper();
    if (up == QStringLiteral("P8") || up == QStringLiteral("8VA")) { outIndex = 25; return true; }
    if (up == QStringLiteral("P5")) { outIndex = 14; return true; }
    if (up == QStringLiteral("P4")) { outIndex = 11; return true; }
    if (up == QStringLiteral("P1")) { outIndex = 0; return true; }
    return false;
}

inline mu::engraving::DynamicType parseDynamicType(const QString& marking)
{
    using mu::engraving::DynamicType;
    const QString m = marking.trimmed().toLower();
    if (m == QStringLiteral("ppp")) return DynamicType::PPP;
    if (m == QStringLiteral("pp")) return DynamicType::PP;
    if (m == QStringLiteral("p")) return DynamicType::P;
    if (m == QStringLiteral("mp")) return DynamicType::MP;
    if (m == QStringLiteral("mf")) return DynamicType::MF;
    if (m == QStringLiteral("f")) return DynamicType::F;
    if (m == QStringLiteral("ff")) return DynamicType::FF;
    if (m == QStringLiteral("fff")) return DynamicType::FFF;
    if (m == QStringLiteral("sfz")) return DynamicType::SFZ;
    if (m == QStringLiteral("fp")) return DynamicType::FP;
    return DynamicType::OTHER;
}

} // namespace mu::appshell::gm_internal
