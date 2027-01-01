mod imgprep;
mod musicxml;

use clap::{Parser, Subcommand};
use std::path::PathBuf;
use std::process::ExitCode;

#[derive(Parser)]
#[command(name = "symscore_rs", version = env!("CARGO_PKG_VERSION"), about = "Native Rust core for Graceful Melody")]
struct Cli {
    #[command(subcommand)]
    command: Commands,
}

#[derive(Subcommand)]
enum Commands {
    /// Inspect MusicXML/MXL structure (parts, clefs, keys, rehearsal marks, meters)
    Inspect {
        #[arg(value_name = "SCORE")]
        path: PathBuf,
    },
    /// Validate orchestral MusicXML/MXL (anacrusis, beats, violin range, ties, bar alignment)
    Validate {
        #[arg(value_name = "SCORE")]
        path: PathBuf,
    },
    /// Extract detailed note sequence for a single part + measure
    Measure {
        #[arg(value_name = "SCORE")]
        path: PathBuf,
        #[arg(long, default_value = "")]
        part: String,
        #[arg(long)]
        measure: String,
    },
    /// Native OMR sheet image preprocessing (shadow normalize, unsharp, skew, staff bands)
    PrepImage {
        #[arg(value_name = "IMAGE")]
        path: PathBuf,
        #[arg(short, long)]
        output: Option<PathBuf>,
        /// Normalize uneven lighting. Pass false to keep original shading.
        #[arg(long, action = clap::ArgAction::Set, default_value_t = true, num_args=0..=1,
              default_missing_value = "true", require_equals = true)]
        normalize_shadows: bool,
    },
    /// Fast sub-10ms count of rehearsal pencil layer & Vi-de cut markers without waking Python
    RehearsalInfo {
        #[arg(value_name = "SCORE")]
        path: PathBuf,
    },
    /// Print native engine status JSON
    Health,
}

fn main() -> ExitCode {
    let cli = Cli::parse();
    let res: Result<String, String> = match cli.command {
        Commands::Inspect { path } => musicxml::inspect_score(&path)
            .and_then(|v| serde_json::to_string(&v).map_err(|e| e.to_string())),
        Commands::Validate { path } => musicxml::validate_score(&path)
            .and_then(|v| serde_json::to_string(&v).map_err(|e| e.to_string())),
        Commands::Measure { path, part, measure } => musicxml::measure_detail(&path, &part, &measure)
            .and_then(|v| serde_json::to_string(&v).map_err(|e| e.to_string())),
        Commands::PrepImage {
            path,
            output,
            normalize_shadows,
        } => imgprep::preprocess_sheet_image(&path, output.as_deref(), normalize_shadows)
            .and_then(|v| serde_json::to_string(&v).map_err(|e| e.to_string())),
        Commands::RehearsalInfo { path } => musicxml::inspect_rehearsal_layer(&path)
            .and_then(|v| serde_json::to_string(&v).map_err(|e| e.to_string())),
        Commands::Health => Ok(serde_json::json!({
            "engine": "symscore_rs",
            "version": env!("CARGO_PKG_VERSION"),
            "status": "ready"
        })
        .to_string()),
    };

    match res {
        Ok(json) => {
            println!("{json}");
            ExitCode::SUCCESS
        }
        Err(err) => {
            eprintln!("{}", serde_json::json!({ "error": err }));
            ExitCode::FAILURE
        }
    }
}
