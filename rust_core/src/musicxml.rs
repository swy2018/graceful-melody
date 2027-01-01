use roxmltree::{Document, Node};
use serde::Serialize;
use std::collections::{HashMap, HashSet};
use std::fs;
use std::io::{Cursor, Read};
use std::path::Path;
use std::time::Instant;
use zip::ZipArchive;

#[derive(Debug, Serialize)]
pub struct PartSummary {
    pub id: String,
    pub name: String,
    pub clef: String,
    pub key_fifths: i32,
    pub key_name: String,
    pub time_sig: String,
    pub measure_count: usize,
}

#[derive(Debug, Serialize)]
pub struct RehearsalMark {
    pub label: String,
    pub measure: String,
}

#[derive(Debug, Serialize)]
pub struct TimeChange {
    pub measure: String,
    pub time_sig: String,
}

#[derive(Debug, Serialize)]
pub struct ScoreInspectResult {
    pub title: String,
    pub composer: String,
    pub part_count: usize,
    pub measure_count: usize,
    pub parts: Vec<PartSummary>,
    pub rehearsal_marks: Vec<RehearsalMark>,
    pub time_changes: Vec<TimeChange>,
    pub elapsed_ms: f64,
}

#[derive(Debug, Serialize)]
pub struct ValidationIssue {
    pub part_index: usize,
    // Printed measure labels may repeat across movements or start at zero.
    pub bar_position: Option<usize>,
    pub severity: String, // "error" | "warning"
    pub part_id: String,
    pub part_name: String,
    pub measure: String,
    pub code: String,
    pub message: String,
}

#[derive(Debug, Serialize)]
pub struct ValidationResult {
    pub ok: bool,
    pub part_count: usize,
    pub measure_count: usize,
    pub error_count: usize,
    pub warning_count: usize,
    pub issues: Vec<ValidationIssue>,
    pub elapsed_ms: f64,
}

#[derive(Debug, Serialize)]
pub struct MeasureNoteInfo {
    pub index: usize,
    pub is_rest: bool,
    pub is_chord: bool,
    pub pitch: String,
    pub midi: Option<f64>,
    pub duration_beats: f64,
    pub note_type: String,
    pub voice: String,
    pub tie: String,
    pub slur: String,
    pub bowing: String,
    pub fingering: String,
}

#[derive(Debug, Serialize)]
pub struct MeasureDetailResult {
    pub part_id: String,
    pub part_name: String,
    pub measure: String,
    pub time_sig: String,
    pub expected_beats: Option<f64>,
    pub actual_beats: f64,
    pub notes: Vec<MeasureNoteInfo>,
    pub elapsed_ms: f64,
}

fn decode_xml(raw: Vec<u8>) -> Result<String, String> {
    let little = raw.starts_with(&[0xff, 0xfe]) || raw.starts_with(&[b'<', 0]);
    let big = raw.starts_with(&[0xfe, 0xff]) || raw.starts_with(&[0, b'<']);
    if little || big {
        if raw.len() % 2 != 0 {
            return Err("Incomplete UTF-16 MusicXML".into());
        }
        let words = raw.chunks_exact(2).map(|pair| {
            let bytes = [pair[0], pair[1]];
            if little { u16::from_le_bytes(bytes) } else { u16::from_be_bytes(bytes) }
        });
        return char::decode_utf16(words.skip_while(|&w| w == 0xfeff))
            .collect::<Result<String, _>>().map_err(|e| format!("Invalid UTF-16 MusicXML: {e}"));
    }
    let mut text = String::from_utf8(raw).map_err(|e| format!("Invalid UTF-8 MusicXML: {e}"))?;
    if text.starts_with('\u{feff}') {
        text.remove(0);
    }
    Ok(text)
}

pub fn read_musicxml_text(path: &Path) -> Result<String, String> {
    let raw = fs::read(path).map_err(|e| format!("Failed to read {}: {}", path.display(), e))?;
    if raw.len() >= 2 && raw[0] == b'P' && raw[1] == b'K' {
        let reader = Cursor::new(raw);
        let mut archive = ZipArchive::new(reader).map_err(|e| format!("Invalid MXL zip: {e}"))?;
        let mut target_name: Option<String> = None;

        if archive.index_for_name("META-INF/container.xml").is_some() {
            let mut manifest = Vec::new();
            archive.by_name("META-INF/container.xml").map_err(|e| e.to_string())?
                .read_to_end(&mut manifest).map_err(|e| e.to_string())?;
            let xml = decode_xml(manifest)?;
            let doc = Document::parse(&xml).map_err(|e| format!("Invalid MXL manifest: {e}"))?;
            target_name = doc.descendants().find(|node| node.has_tag_name("rootfile"))
                .and_then(|entry| entry.attribute("full-path")).filter(|n| !n.is_empty()).map(str::to_owned);
        }
        if target_name.is_none() {
            for i in 0..archive.len() {
                if let Ok(f) = archive.by_index(i) {
                    let name = f.name().to_string();
                    if !name.starts_with("META-INF/")
                        && (name.to_ascii_lowercase().ends_with(".musicxml") || name.to_ascii_lowercase().ends_with(".xml"))
                    {
                        target_name = Some(name);
                        break;
                    }
                }
            }
        }
        let fname = target_name.ok_or_else(|| "No MusicXML entry found inside MXL archive".to_string())?;
        let mut entry = archive.by_name(&fname).map_err(|e| format!("Missing {fname}: {e}"))?;
        let mut xml = Vec::new();
        entry.read_to_end(&mut xml).map_err(|e| format!("Failed reading {fname}: {e}"))?;
        decode_xml(xml)
    } else {
        decode_xml(raw)
    }
}

fn parse_compound_beats(s: &str) -> Option<f64> {
    if s.contains('+') {
        let mut sum = 0.0;
        for part in s.split('+') {
            let v = part.trim().parse::<f64>().ok()?;
            if v <= 0.0 {
                return None;
            }
            sum += v;
        }
        if sum > 0.0 { Some(sum) } else { None }
    } else {
        s.trim().parse::<f64>().ok().filter(|v| *v > 0.0)
    }
}

fn read_meter(time: Node) -> Option<(String, f64)> {
    let values: Vec<_> = time.children().filter(|child| child.has_tag_name("beats")).collect();
    let types: Vec<_> = time.children().filter(|child| child.has_tag_name("beat-type")).collect();
    if values.is_empty() || values.len() != types.len() {
        return None;
    }
    let mut quarters = 0.0;
    let mut labels = Vec::new();
    for (value, kind) in values.iter().zip(types.iter()) {
        let beats = value.text()?.trim();
        let denominator = kind.text()?.trim().parse::<u32>().ok().filter(|n| *n > 0)?;
        quarters += parse_compound_beats(beats)? * 4.0 / f64::from(denominator);
        labels.push(format!("{beats}/{denominator}"));
    }
    quarters.is_finite().then(|| (labels.join("+"), quarters))
}

fn positive_units(node: Node, field: &str) -> Option<f64> {
    child_text(node, field)?.parse::<f64>().ok().filter(|v| v.is_finite() && *v > 0.0)
}

fn child_text<'a>(node: Node<'a, 'a>, tag: &str) -> Option<String> {
    node.children()
        .find(|n| n.has_tag_name(tag))
        .and_then(|n| n.text())
        .map(|t| t.trim().to_string())
        .filter(|s| !s.is_empty())
}

fn desc_text<'a>(node: Node<'a, 'a>, parent: &str, child: &str) -> Option<String> {
    node.children()
        .find(|n| n.has_tag_name(parent))
        .and_then(|p| child_text(p, child))
}

fn fifths_to_key_name(fifths: i32) -> &'static str {
    match fifths {
        -7 => "Cb 大调 / ab 小调",
        -6 => "Gb 大调 / eb 小调",
        -5 => "Db 大调 / bb 小调",
        -4 => "Ab 大调 / f 小调",
        -3 => "Eb 大调 / c 小调",
        -2 => "Bb 大调 / g 小调",
        -1 => "F 大调 / d 小调",
        0 => "C 大调 / a 小调",
        1 => "G 大调 / e 小调",
        2 => "D 大调 / b 小调",
        3 => "A 大调 / f# 小调",
        4 => "E 大调 / c# 小调",
        5 => "B 大调 / g# 小调",
        6 => "F# 大调 / d# 小调",
        7 => "C# 大调 / a# 小调",
        _ => "C 大调",
    }
}

fn pitch_to_midi(step: &str, alter: f64, octave: i32) -> f64 {
    let semi = match step {
        "C" => 0,
        "D" => 2,
        "E" => 4,
        "F" => 5,
        "G" => 7,
        "A" => 9,
        "B" => 11,
        _ => 0,
    };
    (f64::from(octave) + 1.0) * 12.0 + f64::from(semi) + alter
}

fn read_pitch(p: Node) -> Result<(String, f64, i32), String> {
    let step = child_text(p, "step").unwrap_or_default();
    let alter = child_text(p, "alter").unwrap_or_else(|| "0".to_owned())
        .parse::<f64>().ok().filter(|n| n.is_finite()).ok_or("Invalid pitch alteration")?;
    let octave = child_text(p, "octave").and_then(|s| s.parse::<i32>().ok())
        .filter(|n| (0..=9).contains(n)).ok_or("Invalid pitch octave")?;
    if !matches!(step.as_str(), "A"|"B"|"C"|"D"|"E"|"F"|"G") {
        return Err("Invalid pitch step".into());
    }
    Ok((step, alter, octave))
}

fn format_pitch(step: &str, alter: f64, octave: i32) -> String {
    let acc = match alter {
        2.0 => "##",
        1.0 => "#",
        -1.0 => "b",
        -2.0 => "bb",
        0.0 => "",
        _ => return format!("{step}{octave} ({alter:+} st)"),
    };
    format!("{step}{acc}{octave}")
}

fn part_names_map(doc: &Document) -> HashMap<String, String> {
    let mut map = HashMap::new();
    for sp in doc.descendants().filter(|n| n.has_tag_name("score-part")) {
        if let Some(id) = sp.attribute("id") {
            let name = child_text(sp, "part-name").unwrap_or_else(|| id.to_string());
            map.insert(id.to_string(), name);
        }
    }
    map
}

fn parse_score(xml: &str) -> Result<Document<'_>, String> {
    let options = roxmltree::ParsingOptions { allow_dtd: true, ..Default::default() };
    let doc = Document::parse_with_options(xml, options).map_err(|e| format!("XML parse error: {e}"))?;
    let root = doc.root_element();
    if !root.has_tag_name("score-partwise") {
        return Err("Expected score-partwise MusicXML".into());
    }
    let mut ids = HashSet::new();
    for part in root.children().filter(|n| n.has_tag_name("part")) {
        let id = part.attribute("id").unwrap_or_default();
        if id.trim().is_empty() || !ids.insert(id) {
            return Err(format!("Missing or duplicate part ID: {id}"));
        }
        if !part.children().any(|node| node.has_tag_name("measure")) {
            return Err(format!("Empty part: {id}"));
        }
    }
    if ids.is_empty() { return Err("Empty MusicXML score".to_owned()); }
    Ok(doc)
}

pub fn inspect_score(path: &Path) -> Result<ScoreInspectResult, String> {
    let t0 = Instant::now();
    let xml = read_musicxml_text(path)?;
    let doc = parse_score(&xml)?;
    let root = doc.root_element();

    let title = doc
        .descendants()
        .find(|n| n.has_tag_name("movement-title"))
        .and_then(|n| n.text())
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
        .or_else(|| {
            doc.descendants()
                .find(|n| n.has_tag_name("work-title"))
                .and_then(|n| n.text())
                .map(|s| s.trim().to_string())
                .filter(|s| !s.is_empty())
        })
        .unwrap_or_else(|| {
            path.file_stem()
                .and_then(|s| s.to_str())
                .unwrap_or("Untitled")
                .to_string()
        });

    let composer = doc
        .descendants()
        .find(|n| n.has_tag_name("creator") && n.attribute("type") == Some("composer"))
        .and_then(|n| n.text())
        .map(|s| s.trim().to_string())
        .unwrap_or_default();

    let pnames = part_names_map(&doc);
    let mut parts = Vec::new();
    let mut rehearsals = Vec::new();
    let mut seen_marks = HashSet::new();
    let mut time_changes = Vec::new();
    let mut max_measures = 0usize;

    for (p_idx, part) in root.children().filter(|n| n.has_tag_name("part")).enumerate() {
        let pid = part.attribute("id").unwrap_or("P1").to_string();
        let pname = pnames.get(&pid).cloned().unwrap_or_else(|| pid.clone());
        let mut clef = "G2".to_string();
        let mut key_fifths = 0i32;
        let mut time_sig = "4/4".to_string();
        let mut mcount = 0usize;
        let mut seen_first_clef = false;
        let mut seen_first_key = false;
        let mut seen_first_time = false;

        for m in part.children().filter(|n| n.has_tag_name("measure")) {
            mcount += 1;
            let mnum = m.attribute("number").unwrap_or("?").to_string();

            if let Some(attr) = m.children().find(|n| n.has_tag_name("attributes")) {
                if !seen_first_clef {
                    if let Some(c) = attr.children().find(|n| n.has_tag_name("clef")) {
                        let sign = child_text(c, "sign").unwrap_or_else(|| "G".to_string());
                        let line = child_text(c, "line").unwrap_or_else(|| "2".to_string());
                        clef = format!("{sign}{line}");
                        seen_first_clef = true;
                    }
                }
                if !seen_first_key {
                    if let Some(f) = desc_text(attr, "key", "fifths").and_then(|s| s.parse::<i32>().ok()) {
                        key_fifths = f;
                        seen_first_key = true;
                    }
                }
                if let Some(t) = attr.children().find(|n| n.has_tag_name("time")) {
                    let ts = if t.children().any(|n| n.has_tag_name("senza-misura")) {
                        "senza misura".to_string()
                    } else {
                        read_meter(t).map(|v| v.0).unwrap_or_else(|| "—".to_string())
                    };
                    if !seen_first_time {
                        time_sig = ts.clone();
                        seen_first_time = true;
                    }
                    if p_idx == 0 {
                        time_changes.push(TimeChange {
                            measure: mnum.clone(),
                            time_sig: ts,
                        });
                    }
                }
            }

            for dir in m.children().filter(|n| n.has_tag_name("direction")) {
                for reh in dir.descendants().filter(|n| n.has_tag_name("rehearsal")) {
                    let label = reh.text().unwrap_or_default().trim();
                    if !label.is_empty() && seen_marks.insert((mcount, label)) {
                        rehearsals.push((mcount, RehearsalMark {
                            label: label.to_owned(),
                            measure: mnum.clone(),
                        }));
                    }
                }
            }
        }
        max_measures = max_measures.max(mcount);
        parts.push(PartSummary {
            id: pid,
            name: pname,
            clef,
            key_fifths,
            key_name: fifths_to_key_name(key_fifths).to_string(),
            time_sig,
            measure_count: mcount,
        });
    }

    rehearsals.sort_by_key(|(position, _)| *position);
    let rehearsal_marks = rehearsals.into_iter().map(|(_, mark)| mark).collect();
    Ok(ScoreInspectResult {
        title,
        composer,
        part_count: parts.len(),
        measure_count: max_measures,
        parts,
        rehearsal_marks,
        time_changes,
        elapsed_ms: (t0.elapsed().as_secs_f64() * 1000.0 * 100.0).round() / 100.0,
    })
}

pub fn validate_score(path: &Path) -> Result<ValidationResult, String> {
    let t0 = Instant::now();
    let xml = read_musicxml_text(path)?;
    let doc = parse_score(&xml)?;
    let root = doc.root_element();
    let pnames = part_names_map(&doc);

    let mut issues: Vec<ValidationIssue> = Vec::new();
    let mut part_measure_counts: Vec<(String, usize)> = Vec::new();

    for (part_index, part) in root.children().filter(|n| n.has_tag_name("part")).enumerate() {
        let pid = part.attribute("id").unwrap_or("P1").to_string();
        let pname = pnames.get(&pid).cloned().unwrap_or_else(|| pid.clone());
        let pname_lower = pname.to_lowercase();
        let is_violin = pname_lower.contains("violin") || pname_lower.contains("小提琴") || pname_lower.contains("vln");

        let measures: Vec<Node> = part.children().filter(|n| n.has_tag_name("measure")).collect();
        if measures.is_empty() {
            return Err(format!("Empty part: {pid}"));
        }
        part_measure_counts.push((pid.clone(), measures.len()));

        let mut divisions: f64 = 1.0;
        let mut meter = String::from("4/4");
        let mut expected_quarters = 4.0_f64;
        let mut free_time = false;
        let mut pickup_beats: HashMap<String, f64> = HashMap::new();
        let mut active_ties: HashMap<(String, String), Vec<f64>> = HashMap::new();

        for (idx, m) in measures.iter().enumerate() {
            let mnum = m.attribute("number").unwrap_or("?").to_string();
            let is_implicit = m.attribute("implicit") == Some("yes");
            let is_cadenza = m.attribute("non-controlling") == Some("yes")
                || m.descendants()
                    .filter(|n| n.has_tag_name("words"))
                    .any(|w| {
                        w.text()
                            .map(|t| {
                                let tl = t.to_lowercase();
                                tl.contains("cadenza") || tl.contains("senza misura") || tl.contains("ad lib")
                            })
                            .unwrap_or(false)
                    });
            let has_fingered_tremolo = m.descendants().any(|n| {
                n.has_tag_name("tremolo")
                    && matches!(n.attribute("type"), Some("start") | Some("stop"))
            });

            let issue = |code: &str, message: &str| ValidationIssue {
                part_index, bar_position: Some(idx + 1), severity: "error".to_string(),
                part_id: pid.clone(), part_name: pname.clone(), measure: mnum.clone(),
                code: code.to_owned(), message: message.to_owned(),
            };
            let mut voice_quarters: HashMap<String, f64> = HashMap::new();
            let mut rest_voices = std::collections::HashSet::new();
            let mut regular_voices = std::collections::HashSet::new();
            let mut cursor = 0.0_f64;

            let mut onset = 0.0_f64;
            let mut chord_voice: Option<String> = None;
            for child in m.children().filter(|node| node.is_element()) {
                if child.has_tag_name("attributes") {
                    if child.children().any(|n| n.has_tag_name("divisions")) {
                        if let Some(value) = positive_units(child, "divisions") {
                            divisions = value;
                        } else {
                            issues.push(issue("INVALID_DIVISIONS", "每四分音符的时值单位必须为正数"));
                        }
                    }
                    if let Some(time) = child.children().find(|n| n.has_tag_name("time")) {
                        if let Some((label, quarters)) = read_meter(time) {
                            meter = label;
                            expected_quarters = quarters;
                            free_time = false;
                        } else if time.children().any(|n| n.has_tag_name("senza-misura")) {
                            free_time = true;
                        } else {
                            issues.push(issue("INVALID_METER", "拍号无效，请核对拍数与拍值"));
                        }
                    }
                    continue;
                }
                let voice = child_text(child, "voice").unwrap_or_else(|| "1".to_owned());
                if child.has_tag_name("backup") || child.has_tag_name("forward") {
                    chord_voice = None;
                    let Some(delta) = positive_units(child, "duration").map(|v| v / divisions) else {
                        issues.push(issue("INVALID_DURATION", "声部移动时值必须为正数"));
                        continue;
                    };
                    if child.has_tag_name("backup") {
                        if delta > cursor + 1e-9 {
                            issues.push(issue("BACKUP_BEFORE_MEASURE", "声部回退位置早于小节起点"));
                        }
                        cursor = (cursor - delta).max(0.0);
                    } else {
                        cursor += delta;
                        let span = voice_quarters.entry(voice).or_insert(0.0);
                        *span = span.max(cursor);
                    }
                    continue;
                }
                if !child.has_tag_name("note") {
                    continue;
                }
                let note = child;
                let sources = note.children().filter(|n| n.has_tag_name("pitch") || n.has_tag_name("rest")
                    || n.has_tag_name("unpitched")).count();
                if sources != 1 {
                    issues.push(issue("INVALID_PITCH", "音符须指定音高、无固定音高或休止符中的一种"));
                }
                if note.children().any(|n| n.has_tag_name("grace")) {
                    chord_voice = None;
                    continue;
                }
                let is_chord = note.children().any(|n| n.has_tag_name("chord"));
                let is_cue = note.children().any(|n| n.has_tag_name("cue"));
                let is_rest = note.children().any(|n| n.has_tag_name("rest"));
                if is_chord && (chord_voice.as_ref() != Some(&voice) || is_rest) {
                    issues.push(issue("ORPHAN_CHORD", "和弦缺少同声部的起始音符"));
                }
                let Some(duration) = positive_units(note, "duration").map(|v| v / divisions) else {
                    issues.push(issue("INVALID_DURATION", &format!("声部 {voice} 音符时值缺失或无效")));
                    chord_voice = None;
                    continue;
                };
                if !is_chord {
                    chord_voice = (!is_rest).then(|| voice.clone());
                    onset = cursor;
                    cursor += duration;
                }
                if is_cue {
                    continue;
                }
                let span = voice_quarters.entry(voice.clone()).or_insert(0.0);
                *span = span.max(onset + duration);
                if note.children().any(|n| n.has_tag_name("rest") && n.attribute("measure") == Some("yes")) {
                    rest_voices.insert(voice.clone());
                } else {
                    regular_voices.insert(voice.clone());
                }

                if let Some(p) = note.children().find(|n| n.has_tag_name("pitch")) {
                    let Ok((step, alter, oct)) = read_pitch(p) else {
                        issues.push(issue("INVALID_PITCH", "音名、变化音或八度无效"));
                        continue;
                    };
                    let midi = pitch_to_midi(&step, alter, oct);

                    if is_violin && !(55.0..=100.0).contains(&midi) {
                        issues.push(ValidationIssue {
                            part_index,
                            bar_position: Some(idx + 1),
                            severity: "warning".to_string(),
                            part_id: pid.clone(),
                            part_name: pname.clone(),
                            measure: mnum.clone(),
                            code: "VIOLIN_RANGE".to_string(),
                            message: format!(
                                "小提琴音高 {} 超出常规演奏音域 (G3–E7)",
                                format_pitch(&step, alter, oct)
                            ),
                        });
                    }

                    // Cross-pitch tie consistency check
                    let has_tie_stop = note
                        .children()
                        .any(|n| n.has_tag_name("tie") && n.attribute("type") == Some("stop"));
                    let has_tie_start = note
                        .children()
                        .any(|n| n.has_tag_name("tie") && n.attribute("type") == Some("start"));
                    let tie_voice = (child_text(note,"staff").unwrap_or_else(|| "1".to_string()),voice.clone());
                    if has_tie_stop {
                        if let Some(pending) = active_ties.get_mut(&tie_voice) {
                            if let Some(pos) = pending.iter().position(|pitch| (*pitch - midi).abs() < 1e-9) {
                                pending.remove(pos);
                            } else if let Some(prev_midi) = pending.pop() {
                                issues.push(ValidationIssue {
                                    part_index,
                                    bar_position: Some(idx + 1),
                                    severity: "warning".to_string(),
                                    part_id: pid.clone(),
                                    part_name: pname.clone(),
                                    measure: mnum.clone(),
                                    code: "CROSS_PITCH_TIE".to_string(),
                                    message: format!(
                                        "延音线前后音高不一致 (MIDI {} → {})",
                                        prev_midi, midi
                                    ),
                                });
                            }
                        }
                    }
                    if has_tie_start {
                        active_ties.entry(tie_voice).or_default().push(midi);
                    }
                }
            }

            if free_time || is_cadenza {
                continue;
            }
            let short_bar = voice_quarters.values().all(|q| *q < expected_quarters - 0.02);
            let mut voices: Vec<_> = voice_quarters.into_iter().collect();
            voices.sort_by(|a, b| a.0.cmp(&b.0));
            for (voice, main_q) in voices {
                if rest_voices.contains(&voice) && !regular_voices.contains(&voice) {
                    continue;
                }
                if is_implicit && idx > 0 && short_bar {
                    continue;
                }
                let diff = (main_q - expected_quarters).abs();
                if diff > 0.02 {
                    if has_fingered_tremolo && (main_q - expected_quarters * 2.0).abs() <= 0.05 {
                        // Valid classical fingered-tremolo double-duration notation
                    } else if idx == 0 && short_bar {
                        pickup_beats.insert(voice.clone(), main_q);
                    } else if idx + 1 == measures.len()
                        && pickup_beats.get(&voice)
                            .map(|p| ((p + main_q) - expected_quarters).abs() <= 0.05)
                            .unwrap_or(false)
                    {
                        // Valid complementary final bar matching anacrusis!
                    } else {
                        issues.push(ValidationIssue {
                            part_index,
                            bar_position: Some(idx + 1),
                            severity: "error".to_string(),
                            part_id: pid.clone(),
                            part_name: pname.clone(),
                            measure: mnum.clone(),
                            code: "BEAT_MISMATCH".to_string(),
                            message: format!(
                                "声部 {voice} 拍值不完整，实测 {:.2} 四分拍，预期 {:.2} 四分拍 ({meter})",
                                main_q, expected_quarters
                            ),
                        });
                    }
                }
            }
        }
    }

    // Check multi-part bar count alignment
    if part_measure_counts.len() > 1 {
        let first_cnt = part_measure_counts[0].1;
        for (part_index, (pid, cnt)) in part_measure_counts.iter().enumerate().skip(1) {
            if *cnt != first_cnt {
                let pname = pnames.get(pid).cloned().unwrap_or_else(|| pid.clone());
                issues.push(ValidationIssue {
                    part_index,
                    bar_position: None,
                    severity: "error".to_string(),
                    part_id: pid.clone(),
                    part_name: pname,
                    measure: "ALL".to_string(),
                    code: "PART_LENGTH_MISMATCH".to_string(),
                    message: format!("声部小节数不对齐：{} 小节（首声部为 {} 小节）", cnt, first_cnt),
                });
            }
        }
    }

    let error_count = issues.iter().filter(|i| i.severity == "error").count();
    let warning_count = issues.iter().filter(|i| i.severity == "warning").count();
    let measure_count = part_measure_counts.iter().map(|(_, c)| *c).max().unwrap_or(0);

    Ok(ValidationResult {
        ok: error_count == 0,
        part_count: part_measure_counts.len(),
        measure_count,
        error_count,
        warning_count,
        issues,
        elapsed_ms: (t0.elapsed().as_secs_f64() * 1000.0 * 100.0).round() / 100.0,
    })
}

pub fn measure_detail(path: &Path, part_id: &str, measure_num: &str) -> Result<MeasureDetailResult, String> {
    let t0 = Instant::now();
    let xml = read_musicxml_text(path)?;
    let doc = parse_score(&xml)?;
    let root = doc.root_element();
    let pnames = part_names_map(&doc);

    let part = root
        .children()
        .find(|n| n.has_tag_name("part") && (part_id.is_empty() || n.attribute("id") == Some(part_id)))
        .ok_or_else(|| format!("Part '{part_id}' not found"))?;
    let actual_pid = part.attribute("id").unwrap_or("P1").to_string();
    let part_name = pnames.get(&actual_pid).cloned().unwrap_or_else(|| actual_pid.clone());

    let mut divisions = 1.0f64;
    let mut expected_beats = Some(4.0_f64);
    let mut target_m: Option<Node> = None;
    let mut time_sig = String::from("4/4");

    let mut opening_units = divisions;
    for m in part.children().filter(|n| n.has_tag_name("measure")) {
        if target_m.is_some() {
            if m.attribute("number") == Some(measure_num) {
                return Err(format!("Ambiguous measure number '{measure_num}'"));
            }
            continue;
        }
        opening_units = divisions;
        for attr in m.children().filter(|n| n.has_tag_name("attributes")) {
            if attr.children().any(|n| n.has_tag_name("divisions")) {
                divisions = positive_units(attr, "divisions").ok_or("Invalid divisions")?;
            }
            if let Some(time) = attr.children().find(|n| n.has_tag_name("time")) {
                if let Some((label, beats)) = read_meter(time) {
                    time_sig = label;
                    expected_beats = Some(beats);
                } else if time.children().any(|n| n.has_tag_name("senza-misura")) {
                    time_sig = "senza misura".to_string();
                    expected_beats = None;
                }
            }
        }
        if m.attribute("number") == Some(measure_num) {
            target_m = Some(m);
        }
    }
    divisions = opening_units;

    let m = target_m.ok_or_else(|| format!("Measure '{measure_num}' not found in part '{actual_pid}'"))?;
    let mut notes = Vec::new();
    let mut actual_beats = 0.0f64;

    let mut cursor = 0.0_f64;
    let mut onset = 0.0_f64;
    for note in m.children().filter(|n| n.is_element()) {
        if note.has_tag_name("attributes") && note.children().any(|n| n.has_tag_name("divisions")) {
            divisions = positive_units(note, "divisions").ok_or("Invalid divisions")?;
            continue;
        }
        let grace = note.children().any(|n| n.has_tag_name("grace"));
        if !(note.has_tag_name("note") || note.has_tag_name("forward") || note.has_tag_name("backup")) {
            continue;
        }
        let dur_q = if grace { 0.0 } else {
            child_text(note,"duration").and_then(|s| s.parse::<f64>().ok())
                .filter(|d| d.is_finite() && *d > 0.0).ok_or("Invalid duration")? / divisions
        };
        if note.has_tag_name("backup") {
            if dur_q > cursor + 1e-9 {
                return Err("Backup before measure start".into());
            }
            cursor = (cursor - dur_q).max(0.0);
            continue;
        }
        let is_rest = note.children().any(|n| n.has_tag_name("rest"));
        let is_chord = note.children().any(|n| n.has_tag_name("chord"));
        let voice = child_text(note, "voice").unwrap_or_else(|| "1".to_string());
        if !is_chord {
            onset = cursor;
            cursor += dur_q;
        }
        actual_beats = actual_beats.max(onset + dur_q);
        if note.has_tag_name("forward") { continue; }
        let note_type = child_text(note, "type").unwrap_or_default();

        let (pitch, midi) = if is_rest {
            ("休止".to_string(), None)
        } else if let Some(p) = note.children().find(|n| n.has_tag_name("pitch")) {
            let (step, alter, oct) = read_pitch(p)?;
            (format_pitch(&step, alter, oct), Some(pitch_to_midi(&step, alter, oct)))
        } else {
            ("未知".to_string(), None)
        };

        let tie = note
            .children()
            .filter(|n| n.has_tag_name("tie"))
            .filter_map(|n| n.attribute("type"))
            .collect::<Vec<_>>()
            .join("+");
        let slur = note
            .descendants()
            .filter(|n| n.has_tag_name("slur"))
            .filter_map(|n| n.attribute("type"))
            .collect::<Vec<_>>()
            .join("+");
        let mut bowing = String::new();
        if note.descendants().any(|n| n.has_tag_name("down-bow")) {
            bowing = "下弓 ∏".to_string();
        } else if note.descendants().any(|n| n.has_tag_name("up-bow")) {
            bowing = "上弓 V".to_string();
        }
        let fingering = note
            .descendants()
            .find(|n| n.has_tag_name("fingering"))
            .and_then(|n| n.text())
            .map(|s| s.trim().to_string())
            .unwrap_or_default();

        notes.push(MeasureNoteInfo {
            index: notes.len() + 1,
            is_rest,
            is_chord,
            pitch,
            midi,
            duration_beats: dur_q,
            note_type,
            voice,
            tie,
            slur,
            bowing,
            fingering,
        });
    }

    Ok(MeasureDetailResult {
        part_id: actual_pid,
        part_name,
        measure: measure_num.to_string(),
        time_sig,
        expected_beats,
        actual_beats,
        notes,
        elapsed_ms: (t0.elapsed().as_secs_f64() * 1000.0 * 100.0).round() / 100.0,
    })
}

#[derive(Serialize)]
pub struct RehearsalLayerInfo {
    pub total_rehearsal_elements: usize,
    pub total_vide_elements: usize,
    pub elapsed_ms: f64,
}

/// Sub-10ms native Rust scan counting tagged rehearsal-pencil (`id="gm-reh-..."` or `#1E40AF`) and Vi-de markers
/// so score-open UI badges NEVER trigger a Python sidecar cold start.
pub fn inspect_rehearsal_layer(path: &Path) -> Result<RehearsalLayerInfo, String> {
    let t0 = Instant::now();
    let xml = read_musicxml_text(path)?;
    let doc = parse_score(&xml)?;
    let mut reh_cnt = 0usize;
    let mut vide_cnt = 0usize;
    let mut matched_reh: HashSet<roxmltree::NodeId> = HashSet::new();
    for node in doc.descendants().filter(|n| n.is_element()) {
        // Never double-count descendants inside an already-matched rehearsal-layer element
        if node.ancestors().skip(1).any(|a| matched_reh.contains(&a.id())) {
            continue;
        }
        let id = node.attribute("id").unwrap_or("");
        if id.starts_with("gm-reh-") {
            matched_reh.insert(node.id());
            reh_cnt += 1;
        } else if id.starts_with("gm-vide-") {
            vide_cnt += 1;
        } else if let Some(col) = node.attribute("color") {
            if col.eq_ignore_ascii_case("#1E40AF") {
                let tag = node.tag_name().name();
                let parent_tag = node.parent_element().map(|p| p.tag_name().name()).unwrap_or("");
                let matched = match tag {
                    "up-bow" | "down-bow" | "fingering" => parent_tag == "technical",
                    "staccato" | "accent" | "strong-accent" | "tenuto" | "detached-legato" | "staccatissimo" => parent_tag == "articulations",
                    "slur" => parent_tag == "notations",
                    "words" | "dynamics" | "wedge" => parent_tag == "direction-type" || parent_tag == "notations",
                    _ => false,
                };
                if matched {
                    matched_reh.insert(node.id());
                    reh_cnt += 1;
                }
            }
        }
    }
    Ok(RehearsalLayerInfo {
        total_rehearsal_elements: reh_cnt,
        total_vide_elements: vide_cnt,
        elapsed_ms: (t0.elapsed().as_secs_f64() * 1000.0 * 100.0).round() / 100.0,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;

    fn validate_fixture(xml: &str, label: &str) -> Result<ValidationResult, String> {
        let tmp = std::env::temp_dir().join(format!("gm_{}_{}.musicxml", std::process::id(), label));
        fs::write(&tmp, xml).unwrap();
        validate_score(&tmp)
    }

    #[test]
    fn malformed_time_values_are_located_in_the_right_bar() {
        for (body, code) in [
            ("<note><rest/><duration>0</duration></note>", "INVALID_DURATION"),
            ("<note><rest measure='yes'/></note>", "INVALID_DURATION"),
            ("<backup><duration>1</duration></backup><note><rest/><duration>4</duration></note>", "BACKUP_BEFORE_MEASURE"),
            ("<forward><duration>-2</duration></forward><note><rest/><duration>4</duration></note>", "INVALID_DURATION"),
            ("<note><chord/><pitch><step>D</step><octave>4</octave></pitch><duration>4</duration></note>", "ORPHAN_CHORD"),
            ("<attributes><divisions>0</divisions></attributes><note><rest/><duration>4</duration></note>", "INVALID_DIVISIONS"),
            ("<note><pitch><step>H</step><octave>4</octave></pitch><duration>4</duration></note>", "INVALID_PITCH"),
        ] {
            let xml = format!("<score-partwise><part id='P1'><measure number='0'>{body}</measure></part></score-partwise>");
            let output = validate_fixture(&xml, "malformed_timing").unwrap();
            assert!(!output.ok && output.issues.iter().any(|i| i.code == code && i.measure == "0"
                && i.part_index == 0 && i.bar_position == Some(1) && i.severity=="error"), "{code}");
        }
    }

    #[test]
    fn a_short_second_voice_does_not_make_a_full_bar_a_pickup() {
        let xml = r#"<score-partwise><part id="P1"><measure number="1">
            <note><rest/><duration>4</duration><voice>1</voice></note>
            <backup><duration>2</duration></backup>
            <note><rest/><duration>1</duration><voice>2</voice></note>
        </measure></part></score-partwise>"#;
        let result = validate_fixture(xml, "partial_entrance").unwrap();
        assert_eq!(result.error_count, 1);
        assert_eq!(result.issues[0].code, "BEAT_MISMATCH");
        assert!(result.issues[0].message.contains("声部 2"));
    }

    #[test]
    fn free_time_persists_until_meter_returns() {
        let xml = r#"<score-partwise><part id="P1">
        <measure number="1"><attributes><time><senza-misura/></time></attributes>
        <note><rest/><duration>6</duration></note></measure>
        <measure number="2"><note><rest/><duration>1</duration></note></measure>
        <measure number="3"><attributes><time><beats>3</beats><beat-type>4</beat-type></time></attributes>
        <note><rest/><duration>2</duration></note></measure></part></score-partwise>"#;
        let path = std::env::temp_dir().join(format!("gm_{}_free.musicxml", std::process::id()));
        fs::write(&path, xml).unwrap();
        let result = validate_score(&path).unwrap();
        assert_eq!(result.error_count, 1);
        assert_eq!(result.issues[0].measure, "3");
        let free = measure_detail(&path, "P1", "2").unwrap();
        assert_eq!(free.time_sig, "senza misura");
        assert_eq!(free.expected_beats, None);
        assert_eq!(measure_detail(&path, "P1", "3").unwrap().time_sig, "3/4");
    }

    #[test]
    fn multiple_meters_and_timing_changes_in_one_bar() {
        let xml = r#"<score-partwise><part id="P1"><measure number="1">
        <attributes><divisions>2</divisions><time><beats>2</beats><beat-type>4</beat-type>
        <beats>3</beats><beat-type>8</beat-type></time></attributes>
        <note><rest/><duration>4</duration></note>
        <attributes><divisions>4</divisions></attributes><note><rest/><duration>6</duration></note>
        </measure><measure number="2"><note><rest/><duration>14</duration></note></measure></part></score-partwise>"#;
        let path = std::env::temp_dir().join(format!("gm_{}_mixed_beats.musicxml", std::process::id()));
        fs::write(&path, xml).unwrap();
        let result = validate_score(&path).unwrap();
        assert!(result.ok && result.issues.is_empty(), "{:?}", result.issues);
        for number in ["1", "2"] {
            let detail = measure_detail(&path, "P1", number).unwrap();
            assert_eq!(detail.expected_beats, Some(3.5));
            assert_eq!(detail.actual_beats, 3.5);
            assert_eq!(detail.time_sig, "2/4+3/8");
        }
    }

    #[test]
    fn targets_second_part_after_pickup_without_guessing_numbers() {
        let xml = r#"<score-partwise>
          <part id="flute"><measure number="0"/><measure number="1"/><measure number="2"/></part>
          <part id="cello">
            <measure number="0" implicit="yes"><note><rest/><duration>1</duration></note></measure>
            <measure number="1a"><note><rest/><duration>2</duration></note></measure>
          </part>
        </score-partwise>"#;
        let result = validate_fixture(xml, "issue_target").unwrap();
        assert_eq!(result.error_count, 2);
        let beat = result.issues.iter().find(|i| i.code == "BEAT_MISMATCH").unwrap();
        assert_eq!((beat.part_index, beat.bar_position, beat.measure.as_str()), (1, Some(2), "1a"));
        let length = result.issues.iter().find(|i| i.code == "PART_LENGTH_MISMATCH").unwrap();
        assert_eq!((length.part_index, length.bar_position), (1, None));
    }

    #[test]
    fn inspection_requires_a_real_unique_part_and_a_bar() {
        let path = std::env::temp_dir().join(format!("gm_{}_inspect.musicxml", std::process::id()));
        for raw in [
            "<score-partwise/>",
            "<not-a-score><part id='P1'><measure number='1'/></part></not-a-score>",
            "<score-partwise><part id='P1'/></score-partwise>",
            "<score-partwise><part id='P1'><measure number='1'/></part><part id='P1'><measure number='2'/></part></score-partwise>",
        ] {
            fs::write(&path, raw).unwrap();
            assert!(inspect_score(&path).is_err(), "{raw}");
            assert!(validate_score(&path).is_err(), "{raw}");
            assert!(measure_detail(&path,"P1","1").is_err(), "{raw}");
        }
    }

    #[test]
    fn reads_utf16_and_keeps_later_part_rehearsals_in_bar_order() {
        let xml = r#"<?xml version="1.0" encoding="UTF-16"?>
        <score-partwise><work><work-title>弦乐 · Étude</work-title></work>
        <part id="flute"><measure number="0"/><measure number="1">
          <direction><direction-type><rehearsal>B</rehearsal></direction-type></direction>
        </measure></part>
        <part id="cello"><measure number="0">
          <direction><direction-type><rehearsal>A</rehearsal></direction-type></direction>
        </measure><measure number="1">
          <direction><direction-type><rehearsal>B</rehearsal></direction-type></direction>
        </measure></part></score-partwise>"#;
        let path = std::env::temp_dir().join(format!("gm_{}_title.musicxml", std::process::id()));
        for little in [false, true] {
            let bytes:Vec<_>=std::iter::once(0xfeffu16).chain(xml.encode_utf16())
                .flat_map(|n| if little { n.to_le_bytes() } else { n.to_be_bytes() }).collect();
            fs::write(&path, bytes).unwrap();
            let result=inspect_score(&path).unwrap();
            assert_eq!(result.title,"弦乐 · Étude");
            assert_eq!(result.rehearsal_marks.iter().map(|r|(r.label.as_str(), r.measure.as_str())).collect::<Vec<_>>(),
                       vec![("A","0"), ("B","1")]);
        }
    }

    #[test]
    fn preserves_short_durations_and_detects_missing_pitch_without_rejecting_percussion() {
        let path = std::env::temp_dir().join(format!("gm_{}_short_note.musicxml",std::process::id()));
        let xml = r#"<score-partwise><part id="P1"><measure number="1">
        <attributes><divisions>64</divisions></attributes>
        <note><unpitched><display-step>C</display-step><display-octave>4</display-octave></unpitched>
        <duration>3</duration><type>128th</type><dot/></note></measure></part></score-partwise>"#;
        fs::write(&path,xml).unwrap();
        assert!(validate_score(&path).unwrap().ok);
        let detail=measure_detail(&path,"P1","1").unwrap();
        assert_eq!(detail.notes[0].duration_beats,3.0 / 64.0);
        assert_eq!(detail.actual_beats,detail.notes[0].duration_beats);
        let missing = xml.replace("<unpitched>", "<missing>").replace("</unpitched>", "</missing>");
        let result=validate_fixture(&missing,"missing_pitch").unwrap();
        assert!(result.issues.iter().any(|i|i.code=="INVALID_PITCH" && i.severity=="error"));
    }

    #[test]
    fn rejects_empty_score() {
        assert!(validate_fixture("<score-partwise/>", "empty").is_err());
    }

    #[test]
    fn checks_secondary_voice_even_with_measure_rest() {
        let xml = r#"<score-partwise><part id="P1">
        <measure number="1"><note><rest/><duration>4</duration></note></measure>
        <measure number="2"><note><rest measure="yes"/><duration>4</duration></note>
        <backup><duration>4</duration></backup>
        <note><pitch><step>A</step><octave>4</octave></pitch><voice>2</voice><duration>2</duration></note>
        </measure></part></score-partwise>"#;
        let res = validate_fixture(xml, "two_voices").unwrap();
        assert_eq!(res.error_count, 1);
        assert_eq!(res.issues[0].measure, "2");
        assert_eq!(res.issues[0].code, "BEAT_MISMATCH");
    }

    #[test]
    fn microtones_and_grouped_meters_survive_across_bars() {
        let xml = r#"<score-partwise><part id="P1">
        <measure number="1"><attributes><divisions>2</divisions><time><beats>3+2</beats><beat-type>8</beat-type></time></attributes>
        <note><pitch><step>C</step><alter>0.5</alter><octave>4</octave></pitch><duration>5</duration><tie type="start"/><voice>2</voice></note></measure>
        <measure number="2"><note><pitch><step>C</step><alter>1</alter><octave>4</octave></pitch><duration>5</duration><tie type="stop"/><voice>2</voice></note>
        </measure></part></score-partwise>"#;
        let path = std::env::temp_dir().join(format!("gm_{}_grouped.musicxml",std::process::id()));
        fs::write(&path,xml).unwrap();
        let first = measure_detail(&path,"P1","1").unwrap();
        let second = measure_detail(&path,"P1","2").unwrap();
        assert_eq!(first.time_sig,"3+2/8");
        assert_eq!(second.time_sig,first.time_sig);
        assert_eq!(first.expected_beats, Some(2.5));
        assert_eq!(first.actual_beats,2.5);
        assert_eq!(first.notes[0].midi.unwrap(),60.5);
        assert_ne!(first.notes[0].pitch,second.notes[0].pitch);
        let result=validate_score(&path).unwrap();
        assert_eq!(result.issues.len(),1);
        assert_eq!(result.issues[0].code,"CROSS_PITCH_TIE");
        assert_eq!(result.issues[0].measure,"2");
    }

    #[test]
    fn chord_ties_are_independent() {
        let mut xml = String::from("<score-partwise><part id='P1'>");
        for (bar, tie) in [(1, "start"), (2, "stop")] {
            xml.push_str(&format!("<measure number='{bar}'>"));
            for (chord, pitch) in [("", "C"), ("<chord/>", "G")] {
                xml.push_str(&format!("<note>{chord}<pitch><step>{pitch}</step><octave>4</octave></pitch><duration>4</duration><tie type='{tie}'/></note>"));
            }
            xml.push_str("</measure>");
        }
        xml.push_str("</part></score-partwise>");
        let res = validate_fixture(&xml, "ties").unwrap();
        assert!(res.ok);
        assert_eq!(res.warning_count, 0);
    }

    #[test]
    fn validates_anacrusis_and_complementary_final_bar() {
        let xml = r#"<?xml version="1.0" encoding="UTF-8"?>
        <score-partwise version="4.0">
          <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
          <part id="P1">
            <measure number="1">
              <attributes><divisions>2</divisions><key><fifths>2</fifths></key>
              <time><beats>4</beats><beat-type>4</beat-type></time>
              <clef><sign>G</sign><line>2</line></clef></attributes>
              <note><pitch><step>A</step><octave>4</octave></pitch><duration>2</duration><type>quarter</type></note>
            </measure>
            <measure number="2">
              <note><pitch><step>D</step><octave>5</octave></pitch><duration>6</duration><type>half</type></note>
            </measure>
          </part>
        </score-partwise>"#;
        let tmp = std::env::temp_dir().join("symscore_rs_test_anacrusis.musicxml");
        fs::write(&tmp, xml).unwrap();
        let res = validate_score(&tmp).unwrap();
        let _ = fs::remove_file(&tmp);
        assert!(res.ok, "Expected anacrusis + complementary final bar to pass: {:?}", res.issues);
        assert_eq!(res.error_count, 0);
    }

    #[test]
    fn detects_beat_mismatch_and_violin_out_of_range() {
        let xml = r#"<?xml version="1.0" encoding="UTF-8"?>
        <score-partwise version="4.0">
          <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
          <part id="P1">
            <measure number="1">
              <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
              <note><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><type>whole</type></note>
            </measure>
            <measure number="2">
              <note><pitch><step>D</step><octave>5</octave></pitch><duration>2</duration><type>half</type></note>
            </measure>
          </part>
        </score-partwise>"#;
        let tmp = std::env::temp_dir().join("symscore_rs_test_err.musicxml");
        fs::write(&tmp, xml).unwrap();
        let res = validate_score(&tmp).unwrap();
        let _ = fs::remove_file(&tmp);
        assert!(!res.ok);
        assert_eq!(res.error_count, 1);
        assert_eq!(res.warning_count, 1);
        assert!(res.issues.iter().any(|i| i.code == "BEAT_MISMATCH"));
        assert!(res.issues.iter().any(|i| i.code == "VIOLIN_RANGE"));
    }

    #[test]
    fn reads_compressed_mxl_by_magic_bytes() {
        let xml = r#"<?xml version="1.0" encoding="UTF-8"?>
        <score-partwise version="4.0">
          <movement-title>Magic MXL Test</movement-title>
          <part-list><score-part id="P1"><part-name>Viola</part-name></score-part></part-list>
          <part id="P1"><measure number="1"><attributes><divisions>1</divisions><clef><sign>C</sign><line>3</line></clef></attributes></measure></part>
        </score-partwise>"#;
        let tmp = std::env::temp_dir().join("symscore_rs_magic.musicxml");
        {
            let file = fs::File::create(&tmp).unwrap();
            let mut z = zip::ZipWriter::new(file);
            let opts = zip::write::SimpleFileOptions::default();
            z.start_file("score.xml", opts).unwrap();
            z.write_all(xml.as_bytes()).unwrap();
            z.finish().unwrap();
        }
        let info = inspect_score(&tmp).unwrap();
        let _ = fs::remove_file(&tmp);
        assert_eq!(info.title, "Magic MXL Test");
        assert_eq!(info.parts[0].clef, "C3");
    }

    #[test]
    fn counts_rehearsal_layer_and_vide_markers_in_rust() {
        let xml = r##"<?xml version="1.0" encoding="UTF-8"?>
        <!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 4.0 Partwise//EN" "http://www.musicxml.org/dtds/partwise.dtd">
        <score-partwise version="4.0">
          <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
          <part id="P1"><measure number="1">
            <direction id="gm-vide-1"><direction-type><words>Vi–</words></direction-type></direction>
            <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration>
              <notations>
                <technical><down-bow id="gm-reh-1" color="#1E40AF"/></technical>
                <slur type="start" number="1" color="#1E40AF"/>
              </notations>
            </note>
          </measure></part>
        </score-partwise>"##;
        let tmp = std::env::temp_dir().join("symscore_rs_rehearsal_test.musicxml");
        fs::write(&tmp, xml).unwrap();
        let info = inspect_rehearsal_layer(&tmp).unwrap();
        let _ = fs::remove_file(&tmp);
        assert_eq!(info.total_rehearsal_elements, 2);
        assert_eq!(info.total_vide_elements, 1);
    }
}
