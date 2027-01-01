use image::{GrayImage, Luma};
use serde::Serialize;
use std::path::Path;
use std::time::Instant;

#[derive(Debug, Serialize)]
pub struct StaffBand {
    pub y_start: u32,
    pub y_end: u32,
    pub height: u32,
}

#[derive(Debug, Serialize)]
pub struct ImagePrepResult {
    pub width: u32,
    pub height: u32,
    pub ink_ratio: f64,
    pub is_blank_or_cover: bool,
    pub estimated_skew_deg: f64,
    pub applied_unsharp: bool,
    pub staff_band_count: usize,
    pub staff_bands: Vec<StaffBand>,
    pub output_path: Option<String>,
    pub elapsed_ms: f64,
}

/// Fast O(W*H) integral-image adaptive shadow normalization & contrast cleanup in pure Rust.
fn adaptive_shadow_normalize(gray: &GrayImage, radius: usize) -> GrayImage {
    let w = gray.width() as usize;
    let h = gray.height() as usize;
    let stride = w + 1;
    let mut integral = vec![0u64; (h + 1) * stride];

    for y in 0..h {
        let mut row_sum = 0u64;
        for x in 0..w {
            row_sum += gray.get_pixel(x as u32, y as u32)[0] as u64;
            integral[(y + 1) * stride + (x + 1)] = integral[y * stride + (x + 1)] + row_sum;
        }
    }

    let mut out = GrayImage::new(w as u32, h as u32);
    for y in 0..h {
        let y0 = y.saturating_sub(radius);
        let y1 = (y + radius + 1).min(h);
        for x in 0..w {
            let x0 = x.saturating_sub(radius);
            let x1 = (x + radius + 1).min(w);
            let area = ((y1 - y0) * (x1 - x0)) as u64;
            let sum = integral[y1 * stride + x1]
                + integral[y0 * stride + x0]
                - integral[y0 * stride + x1]
                - integral[y1 * stride + x0];
            let local_mean = (sum as f64 / area.max(1) as f64).max(1.0);
            let px = gray.get_pixel(x as u32, y as u32)[0] as f64;
            // Normalize local lighting while keeping crisp white background & black ink
            let norm = (px / local_mean * 242.0).clamp(0.0, 255.0);
            let v = if norm > 224.0 { 255u8 } else { norm as u8 };
            out.put_pixel(x as u32, y as u32, Luma([v]));
        }
    }
    out
}

/// Fast 3x3 unsharp mask for low-resolution sheet music scans (<1800px).
fn unsharp_3x3(gray: &GrayImage, amount: f32) -> GrayImage {
    let w = gray.width();
    let h = gray.height();
    let mut out = gray.clone();
    if w < 3 || h < 3 {
        return out;
    }
    for y in 1..(h - 1) {
        for x in 1..(w - 1) {
            let mut sum = 0i32;
            for dy in -1i32..=1 {
                for dx in -1i32..=1 {
                    sum += gray.get_pixel((x as i32 + dx) as u32, (y as i32 + dy) as u32)[0] as i32;
                }
            }
            let blur = sum as f32 / 9.0;
            let orig = gray.get_pixel(x, y)[0] as f32;
            let sharp = (orig + amount * (orig - blur)).clamp(0.0, 255.0) as u8;
            out.put_pixel(x, y, Luma([sharp]));
        }
    }
    out
}

/// Estimate page skew angle via horizontal ink projection variance on downsampled binary grid.
/// Applies a 12% variance-gain guard so straight scans return 0.0 deg.
fn estimate_skew_deg(gray: &GrayImage) -> f64 {
    let w = gray.width() as usize;
    let h = gray.height() as usize;
    if w < 64 || h < 64 {
        return 0.0;
    }
    let step_x = (w / 480).max(1);
    let step_y = (h / 640).max(1);
    let sw = w / step_x;
    let sh = h / step_y;

    let mut dark_pts: Vec<(f64, f64)> = Vec::new();
    // Project in the original aspect ratio. The downsampling steps need
    // not match, especially on a wide conductor score or portrait scan.
    let scale_x = step_x as f64 / step_y as f64;
    let cx = sw as f64 * 0.5;
    let cy = sh as f64 * 0.5;
    for sy in 0..sh {
        let y = (sy * step_y) as u32;
        for sx in 0..sw {
            let x = (sx * step_x) as u32;
            if gray.get_pixel(x, y)[0] < 160 {
                dark_pts.push(((sx as f64 - cx) * scale_x, sy as f64 - cy));
            }
        }
    }
    if dark_pts.len() < 120 {
        return 0.0;
    }

    let proj_var = |deg: f64| -> f64 {
        let rad = deg.to_radians();
        let s = rad.sin();
        let c = rad.cos();
        let mut bins = vec![0u32; sh];
        for &(dx, dy) in &dark_pts {
            // Positive source angles descend to the right in image coordinates.
            let ny = (dy * c - dx * s + cy).round() as isize;
            if ny >= 0 && (ny as usize) < sh {
                bins[ny as usize] += 1;
            }
        }
        let mean = dark_pts.len() as f64 / sh as f64;
        bins.iter()
            .map(|&v| {
                let d = v as f64 - mean;
                d * d
            })
            .sum::<f64>()
            / sh as f64
    };

    let base_var = proj_var(0.0).max(1e-6);
    let mut best_deg = 0.0;
    let mut best_var = base_var;

    for i in -12..=12 {
        let deg = i as f64 * 0.5;
        let v = proj_var(deg);
        if v > best_var {
            best_var = v;
            best_deg = deg;
        }
    }
    // 12% variance-gain guard against rotating straight scores
    if best_var < base_var * 1.12 {
        0.0
    } else {
        best_deg
    }
}

fn detect_staff_bands(gray: &GrayImage) -> Vec<StaffBand> {
    let w = gray.width();
    let h = gray.height();
    let mut row_ink = vec![0u32; h as usize];
    for y in 0..h {
        let mut cnt = 0u32;
        for x in 0..w {
            if gray.get_pixel(x, y)[0] < 175 {
                cnt += 1;
            }
        }
        row_ink[y as usize] = cnt;
    }
    let thresh = ((w as f64) * 0.045).ceil() as u32;
    let gap_merge = (h / 40).max(10);
    let mut raw_bands: Vec<StaffBand> = Vec::new();
    let mut in_band = false;
    let mut start = 0u32;

    for y in 0..h {
        if row_ink[y as usize] >= thresh {
            if !in_band {
                in_band = true;
                start = y;
            }
        } else if in_band {
            let end = y;
            if let Some(last_b) = raw_bands.last_mut() {
                if start <= last_b.y_end + gap_merge {
                    last_b.y_end = end;
                    last_b.height = last_b.y_end - last_b.y_start;
                    in_band = false;
                    continue;
                }
            }
            raw_bands.push(StaffBand {
                y_start: start,
                y_end: end,
                height: end - start,
            });
            in_band = false;
        }
    }
    if in_band {
        if let Some(last_b) = raw_bands.last_mut() {
            if start <= last_b.y_end + gap_merge {
                last_b.y_end = h;
                last_b.height = last_b.y_end - last_b.y_start;
            } else {
                raw_bands.push(StaffBand {
                    y_start: start,
                    y_end: h,
                    height: h - start,
                });
            }
        } else {
            raw_bands.push(StaffBand {
                y_start: start,
                y_end: h,
                height: h - start,
            });
        }
    }
    raw_bands.into_iter().filter(|b| b.height >= 12).collect()
}

pub fn preprocess_sheet_image(
    input_path: &Path,
    output_path: Option<&Path>,
    normalize_shadows: bool,
) -> Result<ImagePrepResult, String> {
    let t0 = Instant::now();
    let img = image::open(input_path).map_err(|e| format!("Cannot open image {}: {e}", input_path.display()))?;
    // Transparent paper is white. Dropping alpha can turn the entire
    // sheet black, since transparent pixels commonly store zero RGB.
    let mut gray = if img.color().has_alpha() {
        let layer = img.into_luma_alpha8();
        GrayImage::from_fn(layer.width(), layer.height(), |x, y| {
            let [value, alpha] = layer.get_pixel(x, y).0;
            let ink = ((255 - u16::from(value)) * u16::from(alpha) + 127) / 255;
            Luma([255 - ink as u8])
        })
    } else {
        img.into_luma8()
    };
    let (w, h) = gray.dimensions();

    if normalize_shadows {
        let rad = ((w.min(h) as usize) / 48).clamp(12, 48);
        gray = adaptive_shadow_normalize(&gray, rad);
    }

    let applied_unsharp = (3..1800).contains(&w) && h >= 3;
    if applied_unsharp {
        gray = unsharp_3x3(&gray, 0.55);
    }

    let dark_px = gray.pixels().filter(|p| p[0] < 175).count();
    let total_px = (w as usize * h as usize).max(1);
    let ink_ratio = dark_px as f64 / total_px as f64;
    let staff_bands = detect_staff_bands(&gray);
    let is_blank_or_cover = ink_ratio < 0.008 || staff_bands.is_empty();
    let estimated_skew_deg = estimate_skew_deg(&gray);

    let saved = if let Some(out) = output_path {
        let format = image::ImageFormat::from_path(out).map_err(|e| e.to_string())?;
        if !matches!(format, image::ImageFormat::Png | image::ImageFormat::Jpeg) {
            return Err("Expected a PNG or JPEG output path".to_owned());
        }
        if let Some(parent) = out.parent() {
            std::fs::create_dir_all(parent).map_err(|e| e.to_string())?;
        }
        let mut file = std::fs::File::create_new(out)
            .map_err(|e| format!("Cannot create a new copy {}: {e}", out.display()))?;
        gray.write_to(&mut file, format).map_err(|e| format!("Failed saving {}: {e}", out.display()))?;
        Some(out.display().to_string())
    } else {
        None
    };

    Ok(ImagePrepResult {
        width: w,
        height: h,
        ink_ratio: (ink_ratio * 10000.0).round() / 10000.0,
        is_blank_or_cover,
        estimated_skew_deg,
        applied_unsharp,
        staff_band_count: staff_bands.len(),
        staff_bands,
        output_path: saved,
        elapsed_ms: (t0.elapsed().as_secs_f64() * 1000.0 * 100.0).round() / 100.0,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_transparent_sheet_has_a_white_background_and_two_staves() {
        use image::{Rgba, RgbaImage};
        let path = std::env::temp_dir().join(format!("gm_{}_透明排练谱.png", std::process::id()));
        let mut image = RgbaImage::new(800, 600);
        for base in [80, 300] {
            for k in 0..5 {
                for x in 20..780 {
                    image.put_pixel(x, base + 10 * k, Rgba([0, 0, 0, 255]));
                }
            }
        }
        image.save(&path).unwrap();
        let report = preprocess_sheet_image(&path, None, true).unwrap();
        assert_eq!(report.staff_band_count, 2);
        assert!(!report.is_blank_or_cover && (0.01..0.03).contains(&report.ink_ratio));
        let blank = GrayImage::from_pixel(12, 80, Luma([255]));
        assert!(detect_staff_bands(&blank).is_empty());
    }

    #[test]
    fn preserves_source_and_existing_output_when_processing() {
        let dir = std::env::temp_dir();
        let source = dir.join(format!("gm_{}_scan.png", std::process::id()));
        let dest = dir.join(format!("gm_{}_annotated.png", std::process::id()));
        let image = image::RgbImage::from_pixel(120, 120, image::Rgb([216, 204, 190]));
        image.save(&source).unwrap();
        let before = std::fs::read(&source).unwrap();
        std::fs::write(&dest, b"ANNOTATED").unwrap();
        for output in [&source, &dest] {
            assert!(preprocess_sheet_image(&source, Some(output), true).is_err());
            assert_eq!(std::fs::read(&source).unwrap(), before);
            assert_eq!(std::fs::read(&dest).unwrap(), b"ANNOTATED");
        }
    }

    #[test]
    fn estimates_source_tilt_in_original_pixels_for_portrait_and_landscape() {
        for (w, h) in [(2400, 800), (800, 2400)] {
            for degrees in [-2.0_f64, 2.0] {
                let mut image = GrayImage::from_pixel(w, h, Luma([255]));
                for base in [h/4, h/2, 3*h/4] {
                    for k in 0..5 {
                        for x in 10..w-10 {
                            let y = (base as f64 + (x as f64 - w as f64 / 2.0) * degrees.to_radians().tan()).round();
                            for dy in 0..3 {
                                image.put_pixel(x, y as u32 + 12*k + dy, Luma([0]));
                            }
                        }
                    }
                }
                let actual = estimate_skew_deg(&image);
                assert!((actual - degrees).abs() <= 0.5, "{w}x{h} expected {degrees} but got {actual}");
            }
        }
    }

    #[test]
    fn detects_horizontal_staff_bands_and_zero_skew() {
        let mut im = GrayImage::from_pixel(400, 300, Luma([255]));
        // Draw 5 crisp horizontal staff lines at y=80..100 and y=180..200
        for base in [80u32, 180u32] {
            for k in 0..5 {
                let y = base + k * 5;
                for x in 20..380 {
                    im.put_pixel(x, y, Luma([10]));
                }
            }
        }
        let bands = detect_staff_bands(&im);
        assert_eq!(bands.len(), 2, "Expected 2 staff bands, got {:?}", bands);
        let skew = estimate_skew_deg(&im);
        assert_eq!(skew, 0.0, "Straight staff should have 0.0 skew, got {skew}");
    }
}
