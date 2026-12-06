#!/usr/bin/env bash
set -u

JQ_BIN="$(command -v jq 2>/dev/null || true)"
if [ -z "$JQ_BIN" ]; then
  for cand in /opt/homebrew/bin/jq /usr/local/bin/jq "$HOME/.local/bin/jq" /usr/bin/jq; do
    if [ -x "$cand" ]; then
      JQ_BIN="$cand"
      break
    fi
  done
fi
if [ -z "$JQ_BIN" ]; then
  exit 0
fi

PAYLOAD="$(cat 2>/dev/null || true)"
if [ -z "$PAYLOAD" ]; then
  exit 0
fi

printf '%s' "$PAYLOAD" | "$JQ_BIN" -r '
  def esc: "\u001b[";
  def reset: esc + "0m";
  def dim: esc + "2m";
  def green: esc + "32m";
  def yellow: esc + "33m";
  def red: esc + "31m";
  def cyan: esc + "36m";

  def fmt_tok:
    if . >= 1000000 then (((. / 100000 | round) / 10) | tostring) + "M"
    elif . >= 1000 then ((. / 1000 | round) | tostring) + "k"
    else (round | tostring)
    end;

  def fmt_usd:
    ((. * 100) | round | tostring) as $s
    | if ($s | length) == 1 then "0.0" + $s
      elif ($s | length) == 2 then "0." + $s
      else ($s[:-2] + "." + $s[-2:])
      end;

  def fmt_dur:
    . as $s
    | if $s >= 86400 then "\(($s / 86400) | floor)d\((($s % 86400) / 3600) | floor)h"
      elif $s >= 3600 then "\(($s / 3600) | floor)h\((($s % 3600) / 60) | floor)m"
      else "\(($s / 60) | ceil)m"
      end;

  def pct_used_color($p):
    if $p >= 85 then red
    elif $p >= 60 then yellow
    else green
    end;

  def pct_rem_color($p):
    if $p < 20 then red
    elif $p < 50 then yellow
    else green
    end;

  def bucket_label($k):
    if $k == "gemini-5h" then "G5h"
    elif $k == "gemini-weekly" then "G7d"
    elif $k == "3p-5h" then "3P5h"
    elif $k == "3p-weekly" then "3P7d"
    else $k
    end;

  if type != "object" then "" else
    (.terminal_width // 120) as $width
    | (.context_window // {}) as $cw
    | ($cw.total_input_tokens // 0) as $in_tok
    | ($cw.total_output_tokens // 0) as $out_tok
    | ($cw.context_window_size // 0) as $win
    | ($cw.used_percentage // (if $win > 0 then (($in_tok + $out_tok) * 100 / $win) else null end)) as $used_pct

    | (
        if ($win > 0 and $used_pct != null) then
          (($used_pct * 10 | round) / 10) as $pct_r
          | ($win * $used_pct / 100) as $used_approx
          | "\(cyan)Ctx\(reset) \(pct_used_color($used_pct))\($pct_r)%\(reset) \(dim)(\($used_approx | fmt_tok)/\($win | fmt_tok))\(reset)"
        else
          "\(cyan)Ctx\(reset) \(dim)--\(reset)"
        end
      ) as $ctx_part

    | (
        if ($width >= 95 and ($in_tok + $out_tok) > 0) then
          ($cw.current_usage.cache_read_input_tokens // 0) as $cache
          | "\(cyan)Tok\(reset) \($in_tok | fmt_tok)↑/\($out_tok | fmt_tok)↓"
            + (if $cache > 0 then " \(dim)(\($cache | fmt_tok)⚡)\(reset)" else "" end)
        else
          null
        end
      ) as $tok_part

    | (.quota // {}) as $q
    | (if ($q | type) == "object" then $q else {} end) as $qobj
    | ($qobj | keys | any(startswith("gemini-"))) as $has_gemini
    | (["gemini-5h", "gemini-weekly", "3p-5h", "3p-weekly"]
        + (($qobj | keys | sort) - ["gemini-5h", "gemini-weekly", "3p-5h", "3p-weekly"])
      ) as $ordered_keys
    | [
        $ordered_keys[] as $k
        | select($qobj | has($k))
        | ($qobj[$k]) as $b
        | select(($b | type) == "object" and ($b.disabled // false) != true)
        | if ($b.remaining_fraction | type) == "number" then
            select(
              (($k | startswith("3p-")) and $has_gemini and ($b.remaining_fraction >= 0.999)
                and (($b.reset_time // "") == "" or (($b.reset_time // "") | startswith("1970"))))
              | not
            )
            | ($b.remaining_fraction * 100 | round) as $rem_pct
            | (if ($b.reset_in_seconds | type) == "number" and ($b.reset_in_seconds > 0)
                  and ((($b.reset_time // "") | startswith("1970")) | not)
               then " \(dim)\($b.reset_in_seconds | fmt_dur)\(reset)"
               else "" end) as $rst
            | "\(bucket_label($k)) \(pct_rem_color($rem_pct))\($rem_pct)%\(reset)\($rst)"
          elif ($b.remaining_amount | type) == "number" then
            "\(bucket_label($k)) \($b.remaining_amount)"
          else
            empty
          end
      ] as $quota_items
    | (if ($quota_items | length) > 0 then ($quota_items | join(" · ")) else null end) as $quota_part

    | (.cost // {}) as $cost
    | (
        if (($cost | type) == "object" and ($cost.total_usd | type) == "number" and $cost.total_usd > 0) then
          "$\($cost.total_usd | fmt_usd)"
          + (if (($cost.subagent_usd | type) == "number" and $cost.subagent_usd > 0)
             then " \(dim)(sub $\($cost.subagent_usd | fmt_usd))\(reset)"
             else "" end)
        else
          null
        end
      ) as $cost_part

    | ([$ctx_part, $tok_part, $quota_part, $cost_part] | map(select(. != null)) | join(" \(dim)│\(reset) "))
  end
' 2>/dev/null || true

exit 0
