//! Date/time helpers shared by `commands.rs` and `openspec.rs`.
//!
//! Previously, two copies of `system_time_to_iso8601` and the
//! Howard Hinnant civil-from-days algorithm drifted independently
//! between `commands.rs` and `openspec.rs`. This module is the
//! single source of truth for both (see #246).
//!
//! The output shape (`YYYY-MM-DDTHH:MM:SSZ`, second-precision UTC)
//! is stable across the crate \u2014 every place that compares two
//! ISO-8601 UTC strings relies on lexicographic == chronological.

use std::time::{SystemTime, UNIX_EPOCH};

/// Render a `SystemTime` as ISO-8601 UTC second-precision
/// (`YYYY-MM-DDTHH:MM:SSZ`). Used everywhere a Rust-side timestamp
/// needs to compare against the openspec CLI's `--json` output,
/// and by the planning-session JSONL writer. Second precision
/// makes lexicographic == chronological.
pub fn system_time_to_iso8601(t: SystemTime) -> String {
    let secs = t
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    // SystemTime can only carry non-negative offsets from the epoch
    // on most platforms (it underflows before 1970), so the cast
    // from u64 to i64 here is lossless for any SystemTime value.
    epoch_to_utc(secs as i64)
}

/// Civil-from-days algorithm adapted from Howard Hinnant's `date`
/// library (public domain). Returns the ISO-8601 UTC string
/// (`YYYY-MM-DDTHH:MM:SSZ`) for the given epoch seconds, where the
/// date is computed via the `days_from_civil` inverse and the
/// time-of-day is derived from the local fraction-of-day.
///
/// Accepts negative values (pre-1970 dates) so unit tests can pin
/// the behavior across the boundary \u2014 important because the
/// previous duplicate copies used unsigned arithmetic and would
/// underflow on negative inputs.
pub fn epoch_to_utc(secs: i64) -> String {
    // Howard Hinnant's `civil_from_days` (public domain) lives
    // inside this helper so a single function owns the formatting
    // contract and the math.
    let days = secs.div_euclid(86_400);
    let secs_of_day = secs.rem_euclid(86_400);
    let hour = (secs_of_day / 3600) as u32;
    let minute = ((secs_of_day % 3600) / 60) as u32;
    let second = (secs_of_day % 60) as u32;

    // 1970-01-01 is day 0 in the civil-from-days direction. The
    // +719468 constant shifts from the Unix epoch (1970-01-01) to
    // the algorithm's day-zero (0000-03-01); the era-based math
    // handles the negative side cleanly without branches.
    let z = days + 719468;
    let era = if z >= 0 { z } else { z - 146096 } / 146097;
    let doe = (z - era * 146097) as u64; // [0, 146096]
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365; // [0, 399]
    let y = yoe as i64 + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100); // [0, 365]
    let mp = (5 * doy + 2) / 153; // [0, 11]
    let d = doy - (153 * mp + 2) / 5 + 1; // [1, 31]
    let m_civil = if mp < 10 { mp + 3 } else { mp - 9 }; // [1, 12]
    let y_civil = if m_civil <= 2 { y + 1 } else { y };
    format!(
        "{:04}-{:02}-{:02}T{:02}:{:02}:{:02}Z",
        y_civil, m_civil, d, hour, minute, second
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Parse `YYYY-MM-DDTHH:MM:SSZ` back to epoch seconds using
    /// only `std` so the round-trip assertions don't depend on
    /// any external crate (the whole point of this module is to
    /// be self-contained — the date math is Howard Hinnant's
    /// public-domain `civil_from_days` algorithm).
    ///
    /// We split the string at `T`, read year/month/day, then hour/
    /// minute/second, and invert the algorithm in `epoch_to_utc`
    /// step by step so any change to the formatter will also
    /// fail this reader — i.e. the round-trip check is genuinely
    /// self-checking rather than tautological.
    fn parse_iso8601(s: &str) -> i64 {
        assert_eq!(s.len(), 20, "expected YYYY-MM-DDTHH:MM:SSZ, got {s:?}");
        assert!(s.ends_with('Z'), "expected trailing Z, got {s:?}");
        let (date, time) = s.split_at(10);
        assert_eq!(time.as_bytes()[0], b'T');
        let time = &time[1..]; // strip 'T'
        let y: i64 = date[0..4].parse().expect("year");
        let m: i64 = date[5..7].parse().expect("month");
        let d: i64 = date[8..10].parse().expect("day");
        let h: i64 = time[0..2].parse().expect("hour");
        let mi: i64 = time[3..5].parse().expect("minute");
        let se: i64 = time[6..8].parse().expect("second");
        // Invert `civil_from_days` (Howard Hinnant, public domain).
        // Day 0 = 1970-01-01; shift by +719468 to the algorithm's
        // epoch (0000-03-01). Match the same era/era-of-era math
        // used in `epoch_to_utc`.
        let month_adj = if m <= 2 { m + 9 } else { m - 3 };
        let year_adj = if m <= 2 { y - 1 } else { y };
        let era = year_adj.div_euclid(400);
        let yoe = year_adj.rem_euclid(400) as u64;
        let doy = ((153 * month_adj + 2) / 5 + d - 1) as u64;
        let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
        let z = era * 146097 + doe as i64 - 719468;
        z * 86_400 + h * 3600 + mi * 60 + se
    }

    #[test]
    fn epoch_to_utc_known_epoch_zero() {
        assert_eq!(epoch_to_utc(0), "1970-01-01T00:00:00Z");
    }

    #[test]
    fn epoch_to_utc_one_billion() {
        // The classic "1 billion epoch seconds" pin: 2001-09-09 01:46:40 UTC.
        assert_eq!(epoch_to_utc(1_000_000_000), "2001-09-09T01:46:40Z");
    }

    #[test]
    fn epoch_to_utc_year_2000_boundary() {
        // 2000-01-01 00:00:00 UTC = 946684800 epoch seconds.
        assert_eq!(epoch_to_utc(946_684_800), "2000-01-01T00:00:00Z");
    }

    #[test]
    fn epoch_to_utc_leap_day_2024() {
        // 2024-02-29 12:34:56 UTC = 1709210096 epoch seconds.
        // Pins that the leap-day math survives the century boundary.
        assert_eq!(epoch_to_utc(1_709_210_096), "2024-02-29T12:34:56Z");
    }

    #[test]
    fn epoch_to_utc_y2k38_max_i32() {
        // 2038-01-19 03:14:07 UTC = 2147483647 (max i32). Catches a
        // regression to signed-32-bit arithmetic.
        assert_eq!(epoch_to_utc(2_147_483_647), "2038-01-19T03:14:07Z");
    }

    #[test]
    fn epoch_to_utc_pre_1970_negative_secs() {
        // 1969-12-31 23:59:59 UTC = -1.
        assert_eq!(epoch_to_utc(-1), "1969-12-31T23:59:59Z");
        // 1969-01-01 00:00:00 UTC = -31_536_000.
        assert_eq!(epoch_to_utc(-31_536_000), "1969-01-01T00:00:00Z");
        // 1968-02-29 00:00:00 UTC (leap day, pre-1970) = -58060800.
        assert_eq!(epoch_to_utc(-58_060_800), "1968-02-29T00:00:00Z");
    }

    #[test]
    fn epoch_to_utc_round_trip_via_std_parser() {
        // Sample several known seconds and confirm the std-only
        // parser reproduces the original input. Guards against
        // accidental sign confusion or off-by-one in the Howard
        // Hinnant math without leaning on chrono.
        for &secs in &[
            0_i64,
            1,
            60,
            3600,
            86_400,
            946_684_800,    // 2000-01-01
            1_000_000_000,  // 2001-09-09
            1_709_210_096,  // 2024-02-29 (leap)
            -1,
            -86_400,        // 1969-12-31
            -31_536_000,    // 1969-01-01
            2_147_483_647,  // y2k38
        ] {
            let formatted = epoch_to_utc(secs);
            let parsed = parse_iso8601(&formatted);
            assert_eq!(
                parsed, secs,
                "round-trip mismatch at secs={secs}: got {formatted} -> {parsed}"
            );
        }
    }

    #[test]
    fn system_time_to_iso8601_epoch_zero_is_1970() {
        assert_eq!(system_time_to_iso8601(UNIX_EPOCH), "1970-01-01T00:00:00Z");
    }

    #[test]
    fn system_time_to_iso8601_year_2000() {
        let t = UNIX_EPOCH + std::time::Duration::from_secs(946_684_800);
        assert_eq!(system_time_to_iso8601(t), "2000-01-01T00:00:00Z");
    }

    #[test]
    fn system_time_to_iso8601_now_is_within_one_second() {
        // Sanity: calling on the current wall clock produces a
        // timestamp whose epoch seconds match what we get by
        // reading the clock a second time. The std-only parser
        // inverts the formatter, so this stays self-checking.
        let before = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_secs() as i64;
        let formatted = system_time_to_iso8601(SystemTime::now());
        let after = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_secs() as i64;
        let parsed = parse_iso8601(&formatted);
        assert!(
            parsed >= before && parsed <= after,
            "now() drifted outside the read window: {formatted} parsed={parsed} before={before} after={after}"
        );
    }
}
