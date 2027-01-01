// Complete bilingual localization layer for 丝竹雅韵 / Graceful Melody (Simplified Chinese default + English).

enum AppLang { zh, en }

class S {
  const S(this.lang);
  final AppLang lang;

  bool get isZh => lang == AppLang.zh;

  String t(String zh, String en) => isZh ? zh : en;

  // Header & Navigation
  String get appTitle => t('丝竹雅韵', 'Graceful Melody');
  String get appFullTitle => t('丝竹雅韵 — Graceful Melody', 'Graceful Melody — 丝竹雅韵');
  String get noScoreLoaded => t('未打开乐谱', 'No score open');
  String get barsUnit => t('小节', 'Bars');
  String get tabOmr => t('OMR 识谱', 'OMR Scan');
  String get tabSplitMerge => t('总谱拆合', 'Split / Merge');
  String get tabEditor => t('精修与移调', 'Edit & Transpose');
  String get tabJianpu => t('简谱互转', 'Jianpu');
  String get railOmr => t('识谱', 'OMR');
  String get railSplit => t('拆合', 'Parts');
  String get railEdit => t('精修', 'Edit');
  String get railJianpu => t('简谱', 'Jianpu');
  String get railSymbols => t('符号库', 'Symbols');
  String get railAbout => t('关于', 'About');
  String get openScore => t('打开乐谱', 'Open Score');
  String get exportMscz => t('导出 .mscz', 'Export .mscz');

  // Statusbar
  String get bootingMsg => t('正在启动 Rust 乐理内核、离线制谱与内置 MuseScore 4 引擎...', 'Starting Rust core, engraving & built-in MuseScore 4...');
  String get rustReady => t('Rust 乐理内核就绪', 'Rust Theory Core Ready');
  String get rustMissing => t('Rust 内核未检测', 'Rust Core Offline');
  String get engineOnline => t('制谱服务已连接', 'Score service connected');
  String get engineOffline => t('制谱后端未连接', 'Backend Disconnected');
  String get ms4BuiltIn => t('已检测到制谱程序', 'Score editor detected');
  String get ms4Missing => t('MuseScore 4 未检测', 'MuseScore 4 Unavailable');
  String get tier3Ready => t('已找到手写模型文件', 'Handwriting model found');
  String get editionBadge => t('丝竹雅韵 v0.1.3 · GPL-3.0 开源', 'Graceful Melody v0.1.3 · GPL-3.0');

  // Editor Workspace
  String get partStructure => t('声部结构', 'PART STRUCTURE');
  String get noScoreHint => t(
        '尚未载入乐谱，请点击右上角「打开乐谱」（支持 .mscz / .musicxml / .mxl）或先运行 OMR 识谱。',
        'No score loaded. Click "Open Score" (.mscz / .musicxml / .mxl) or run OMR Scan.',
      );
  String get rehearsalJump => t('排练号快速定位', 'REHEARSAL MARKS');
  String get measureJump => t('小节跳转', 'Measure Jump');
  String get enterMeasureHint => t('输入小节号', 'Measure #');
  String get jumpBtn => t('定位', 'Go');
  String get recentEdits => t('近期修改记录', 'RECENT EDITS');
  String get waitValidation => t('等待载入乐谱校验', 'Waiting for Score');
  String get validationPassed => t('乐理与拍值校验通过', 'Theory & Beat Check Passed');
  String validationErrors(int n) => t('检出 $n 处拍值异常', '$n Beat/Theory Issue(s)');
  String get waitValidationDesc => t(
        '校验完成后将在此显示结果。',
        'Results appear here when validation finishes.',
      );
  String validationSummary(double ms, int bars, int errs, int warns) => t(
        'Rust 核心 (${ms.toStringAsFixed(2)}ms) · $bars 小节 · $errs 错误 · $warns 提示',
        'Rust Core (${ms.toStringAsFixed(2)}ms) · $bars Bars · $errs Errors · $warns Warnings',
      );

  // Canvas toolbar (Single-window unified MS4 + Verovio)
  String get canvasMs4Live => t('交互精修 (内置 MS4)', 'Interactive Edit (MS4)');
  String get canvasVerovio => t('排印预览 (Verovio)', 'Urtext Preview');
  String get compareScan => t('原稿对照', 'Compare Scan');
  String get compareScanNeedOmr => t('原稿对照 (OMR)', 'Compare (OMR)');
  String get ms4ShowMenu => t('MS4 菜单', 'MS4 Menu');
  String get ms4SyncBtn => t('保存并同步', 'Save & Sync');
  String get ms4Booting => t('正在无边框内嵌唤醒 MuseScore 4 实时精修画布...', 'Embedding borderless MuseScore 4 interactive canvas...');
  String get playAudio => t('试听乐谱', 'Play Audio');
  String get stopAudio => t('停止试听', 'Stop Audio');
  String pageCounter(int cur, int total) => t('第 $cur / $total 页', 'Page $cur / $total');
  String get urtextHeader => t('Urtext Engraving · Verovio C++ 离线矢量制谱', 'Urtext Engraving · Verovio C++ Offline Vector');
  String currentBarBadge(String title, String m) => t('$title · 当前定位第 $m 小节', '$title · Bar $m');

  // Right Inspector
  String get inspectorTitle => t('谱号、移调与小节精修', 'Clef, Transpose & Measure');
  String get targetClefTitle => t('目标谱号转换', 'Clef Conversion');
  String get targetClefSub => t('支持高低音/中音互转', 'Treble / Alto / Bass / 8va');
  String get clefTreble => t('高音 G2', 'Treble G2');
  String get clefAlto => t('中音 C3', 'Alto C3');
  String get clefBass => t('低音 F4', 'Bass F4');
  String get clefTenor => t('次中音 C4', 'Tenor C4');
  String get clef8va => t('高音 8va', 'Treble 8va');
  String get clef8vb => t('高音 8vb', 'Treble 8vb');
  String get origPitch => t('原音高', 'Original Pitch');
  String get up8va => t('+8度', '+8va');
  String get down8vb => t('-8度', '-8vb');
  String get barRangeHint => t('小节范围（如 11-14，留空=全谱）', 'Bar range (e.g. 11-14, empty=All)');
  String get applyClef => t('转谱号', 'Apply Clef');

  String get transposeTitle => t('音程移调', 'Transposition');
  String get transposeSub => t('移调后请核对泛音与等音拼写', 'Check harmonics and spelling after transposition');
  String get intervalHint => t('音程 (如 M2, -m3, P8)', 'Interval (e.g. M2, -m3, P8)');
  String get applyTranspose => t('执行移调', 'Transpose');

  String get quickMarkingsTitle => t('当前小节快捷记号', 'Quick Markings');
  String quickMarkingsSub(String m) => t('写入第 $m 小节', 'Insert at Bar $m');
  String noteSeqTitle(String m) => t('第 $m 小节音符序列', 'Bar $m Notes');
  String get colPitch => t('音高', 'Pitch');
  String get colDur => t('时值', 'Dur');
  String get colBowing => t('弓法 / 操作', 'Bowing / Edit');
  String get noNotes => t('当前小节无音符数据', 'No notes in this measure');
  String get autoPad => t('自动补休止', 'Pad Rest');
  String get insertBar => t('插小节', '+ Bar');
  String get undo => t('撤销', 'Undo');
  String get exportPdf => t('导出 A4 谱架打印 PDF', 'Export Printable A4 PDF');
  String get exportMs4Pdf => t('用内置 MS4 排印出版级 PDF', 'Engrave PDF via Built-in MS4');
  String get saveMusicXml => t('另存为 MusicXML', 'Save as MusicXML');

  // Empty state
  String get emptyTitle => t('在丝竹雅韵打开一份交响乐谱', 'Open an Orchestral Score in Graceful Melody');
  String get emptyDesc => t(
        '直接打开 .mscz / .musicxml / .mxl，在内置无缝嵌入的 MuseScore 4 画布中直接所见即所得精修、跟谱试听、移调与换谱号，或切换至「OMR 识谱」将 PDF/手写谱电子化。',
        'Open .mscz, .musicxml, or .mxl directly inside the embedded MuseScore 4 canvas for WYSIWYG editing, live playback, transposition, and clef conversion, or switch to OMR Scan.',
      );
  String get openLocalScore => t('打开本地乐谱', 'Open Local Score');
  String get goOmr => t('去 OMR 识谱', 'Go to OMR Scan');

  // OMR Workspace
  String get omrHeading => t('纸质 / PDF / 手写乐谱电子化', 'Print / PDF / Manuscript OMR');
  String get omrDesc => t(
        '支持印刷总谱、老旧泛黄扫描件、手写交响分谱与简谱照片。图片载入后由 Rust 原生内核瞬时完成阴影分析与谱行检测。',
        'Supports printed full scores, archival scans, handwritten orchestral parts, and Jianpu photos with instant Rust image analysis.',
      );
  String get pickScanBtn => t('选择 PDF / PNG / JPG 乐谱', 'Select PDF / PNG / JPG Score');
  String get rustImgPrepTitle => t('Rust 原生图像预检', 'Rust Native Image Pre-Check');
  String get omrStrategy => t('识别引擎策略', 'OMR Engine Strategy');
  String get omrPagesLabel => t('识别页码（如 1 或 1-3,5）', 'Pages (e.g. 1 or 1-3,5)');
  String get omrCleanPencil => t('自动去除浅色铅笔弓法涂抹噪点', 'Clean light pencil bowing marks');
  String get omrSinglePart => t('单乐器分谱防误拆（强制归并单声部）', 'Force single-part merge (solo part)');
  String get omrEnrichText => t('OCR 补回方框排练号 / 速度 / 德法意术语', 'OCR recover rehearsal marks / tempo / DE-FR-IT');
  String get startOmr => t('开始离线 OMR 电子化', 'Start Offline OMR');
  String get goEditorProof => t('前往「精修与移调」逐小节校对', 'Open in Editor for Bar Proofreading');
  String get scanPreviewTitle => t('待识别原稿预览', 'Original Scan Preview');
  String get engravedPreviewTitle => t('电子化实时制谱预览 (Verovio)', 'Engraved Preview (Verovio)');

  // Split / Merge Workspace
  String get splitHeading => t('总谱拆分谱（Full Score → Parts）', 'Split Full Score → Parts');
  String get splitDesc => t(
        '自动同步全局排练号/速度/变拍到各分谱，支持智能多小节休止合并与 div. / a 2 分声部拆分。',
        'Propagates rehearsal marks, tempo, and meter changes to every part, with smart multi-measure rests and divisi splitting.',
      );
  String get optMultirest => t('智能合并多小节休止（在排练号与变拍处自动断开）', 'Smart multi-measure rests (break at rehearsal/meter)');
  String get optDivisi => t('自动拆分 div. / a 2 双声部为独立分谱', 'Split div. / a 2 voices into separate parts');
  String get runSplitBtn => t('一键拆分全部乐团分谱', 'Split All Orchestral Parts');
  String get saveZip => t('打包保存 ZIP', 'Save ZIP');
  String get saveBtn => t('保存', 'Save');

  String get mergeHeading => t('分谱合总谱（Parts → Full Score）', 'Merge Parts → Full Score');
  String get mergeDesc => t(
        '严格校验各分谱小节数与变拍对齐，自动按交响乐团标准乐器顺序（木管/铜管/打击/弦乐）排序并添加连谱号。',
        'Enforces measure & meter alignment across parts, sorts in standard orchestral order, and groups staves with brackets.',
      );
  String get addPartsBtn => t('添加多个分谱文件 (.musicxml / .mxl)', 'Add Part Files (.musicxml / .mxl)');
  String get clearList => t('清空列表', 'Clear');
  String get mergedTitleLabel => t('合成总谱标题', 'Merged Score Title');
  String get scorePitchMode => t('总谱记谱模式', 'Score Pitch Mode');
  String get writtenMode => t('移调乐器记谱（常规交响总谱 Written）', 'Transposed (Standard Written Score)');
  String get concertMode => t('实音总谱（C-Score Concert Pitch）', 'Concert Pitch (C-Score)');
  String get optStripCues => t('合并时自动剥离分谱中的 Cue 提示小音符', 'Strip cue notes from parts when merging');
  String get optOrchSort => t('按标准交响乐团声部顺序自动排序并分组', 'Sort in standard orchestral score order');

  // Jianpu & Symbols
  String get jianpuHeading => t('五线谱 ↔ 简谱双向引擎', 'Staff ↔ Jianpu Bidirectional Engine');
  String get jianpuDesc => t(
        '支持首调（Movable Do）与固定调（Fixed Do）互转，以及拍照/扫描简谱直接 OMR 识别。',
        'Supports Movable Do and Fixed Do conversion plus offline Jianpu photo/PDF OMR.',
      );
  String get toMovable => t('当前乐谱 → 首调简谱', 'Score → Movable Do');
  String get toFixed => t('当前乐谱 → 固定调', 'Score → Fixed Do');
  String get jianpuPhotoOmr => t('从简谱照片 / PDF 离线 OMR 识别', 'Offline Jianpu Photo / PDF OMR');
  String get jianpuToStaff => t('将上述简谱转为五线谱并进入精修台', 'Convert Jianpu → Staff & Edit');

  String get symbolsHeading => t('个人生僻手写符号词典', 'Custom Handwritten Symbol Dictionary');
  String get symbolsDesc => t(
        '遇到俄版/德版/法版或乐团手写专有缩写（如 mit Dämpfer / get. / Gr. Tr.）可录入映射，识别后自动归一。',
        'Map regional (DE/FR/IT/RU) or personal handwritten abbreviations to canonical SMuFL markings.',
      );
  String get addSymbolBtn => t('录入个人符号库', 'Save Custom Symbol');
  String get builtinDictTitle => t(
        '内置多国交响乐理记号对照库（德 / 法 / 意 / 俄 / 英 → 中文）',
        'Built-in Multilingual Orchestral Markings Reference (DE / FR / IT / RU / EN)',
      );
}
