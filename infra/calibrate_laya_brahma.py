"""
Creator Brahma — Real Laya Head Fitting & Conformal Calibration Runner
Runs inside `infra-laya-1` to fit & calibrate a Creator Brahma editorial decision head
using Laya's vegaml engine (`agent.fit(..., calibrate=True)`).
"""
import json
from pathlib import Path

QUESTIONS = {
    "should_cover": {
        "type": "noul",
        "instructions": "Should a serious depth-focused creator cover this topic (verified substantive development vs surface hype or off-topic)?",
    },
    "depth_tier": {
        "type": "choice",
        "instructions": "Classify the editorial depth of this candidate topic.",
        "criteria": {
            "deep_verified": "Primary release, benchmark, engineering breakdown, or clinical/official data with real substance",
            "surface_hype": "Unverified rumor, recycled press release, vague clickbait, or off-topic fluff",
        },
    },
}

# 48 balanced multi-niche & tech/AI labeled rows for initial head fitting + held-out calibration
TRAINING_ROWS = [
    # Deep verified tech / AI hardware / tools / business (24 positive)
    ("NVIDIA publishes Blackwell inference latency benchmarks showing 2.4x lower energy per token on edge servers.", True, "deep_verified"),
    ("Open-weight 4B reasoning model released with Apache-2.0 weights and reproducible mobile NPU benchmarks.", True, "deep_verified"),
    ("Firecracker microVMs vs gVisor: production isolation latency comparison for running untrusted AI coding agents.", True, "deep_verified"),
    ("Google DeepMind open-sources new quantization kernel reducing 8B model RAM footprint from 16GB to 4.2GB.", True, "deep_verified"),
    ("Indian GPU cloud pricing drops 35% after new domestic H200 clusters launch in Mumbai and Hyderabad.", True, "deep_verified"),
    ("PostgreSQL 17 introduces streaming I/O and improved VACUUM memory management reducing tail latency by 40%.", True, "deep_verified"),
    ("Apple Silicon M5 neural accelerator architecture whitepaper details unified memory bandwidth gains for local LLMs.", True, "deep_verified"),
    ("GitHub Releases: Ollama v0.9 adds native structured JSON schema enforcement and KV-cache quantization.", True, "deep_verified"),
    ("arXiv paper proves speculative decoding with small draft heads cuts API serving cost by 58% with zero accuracy loss.", True, "deep_verified"),
    ("Cloudflare launches zero-egress R2 object storage tier for indie SaaS developers building AI media apps.", True, "deep_verified"),
    ("TSMC 2nm gate-all-around yield report shows 18% power efficiency improvement for upcoming smartphone SoCs.", True, "deep_verified"),
    ("TypeSafe AI releases System One conformal calibration benchmark comparing calibrated routing against raw LLM prompts.", True, "deep_verified"),
    ("Qualcomm Snapdragon X2 developer kit demonstrates offline 7B vision-language model running at 22 tokens/sec.", True, "deep_verified"),
    ("Hugging Face publishes open multilingual Telugu and Hindi speech recognition dataset with 4,000 verified hours.", True, "deep_verified"),
    ("Anthropic engineering blog breaks down prompt caching architecture and how multi-turn agents cut token spend 70%.", True, "deep_verified"),
    ("RISC-V AI accelerator startup ships open-source compiler stack targeting sub-$99 edge robotics boards.", True, "deep_verified"),
    ("Stripe publishes 2026 creator economy billing report showing net-30 invoice automation cuts late payments by 42%.", True, "deep_verified"),
    ("Meta releases open-source video compression codec reducing 4K Reels upload bandwidth by 31% on 4G networks.", True, "deep_verified"),
    ("Dermatology clinical trial (n=320) compares 2% niacinamide vs 5% niacinamide barrier repair over 12 weeks.", True, "deep_verified"),
    ("Peer-reviewed sunscreen photostability study tests UVAPF retention across 14 Indian market SPF 50 formulations.", True, "deep_verified"),
    ("SEBI circular updates index fund expense ratio caps and direct-plan disclosure rules for retail investors in India.", True, "deep_verified"),
    ("Open-source Whisper turbo variant achieves 4x faster Hindi/Telugu code-mixed transcription on consumer CPUs.", True, "deep_verified"),
    ("Vercel AI Gateway introduces per-key hard spend limits and typed decision model routing at $0.04 per million tokens.", True, "deep_verified"),
    ("Linux 7.0 kernel scheduler patch improves multi-core container fairness for mixed web and background worker workloads.", True, "deep_verified"),

    # Surface hype / unverified rumors / off-topic / clickbait (24 negative)
    ("SHOCKING AI WILL REPLACE EVERY HUMAN JOB TOMORROW!! You won't believe what this secret bot just did!", False, "surface_hype"),
    ("Unverified anonymous Twitter leak claims GPT-9 is already sentient inside a secret bunker.", False, "surface_hype"),
    ("Top 10 generic ChatGPT prompts everyone already saw in 2023 reposted again with zero new updates.", False, "surface_hype"),
    ("Celebrity spotted wearing sunglasses at airport while holding a smartphone.", False, "surface_hype"),
    ("Click here to get rich overnight with this 100% guaranteed viral AI faceless channel hack!", False, "surface_hype"),
    ("Old 2022 article about cryptocurrency crash reposted today with a brand new headline.", False, "surface_hype"),
    ("Vague press release announces synergy partnership between two unknown consulting firms with no product.", False, "surface_hype"),
    ("Rumor from an unverified forum thread says a phone next year might come in a slightly different shade of blue.", False, "surface_hype"),
    ("Listicle of 50 AI tools copied verbatim from another blog without testing a single one.", False, "surface_hype"),
    ("Sponsored advertorial claiming a miracle cream erases all wrinkles in 24 hours with zero clinical data.", False, "surface_hype"),
    ("Motivational quote image saying hustle harder every morning to become a billionaire.", False, "surface_hype"),
    ("Sports match halftime score update unrelated to creator's technology or education niche.", False, "surface_hype"),
    ("Clickbait thumbnail promising 10 million views guaranteed if you post at 6:03 PM.", False, "surface_hype"),
    ("Recycled summary of a 3-year-old Elon Musk interview framed as breaking news today.", False, "surface_hype"),
    ("Unverified WhatsApp forward claiming smartphones cause instant memory loss unless you buy a sticker.", False, "surface_hype"),
    ("Empty GitHub repository with only a README promising an AGI framework coming soon.", False, "surface_hype"),
    ("Random meme thread complaining about Monday mornings with no technical or creator insight.", False, "surface_hype"),
    ("Vague AI hype thread claiming one secret trick makes 100x money with zero proof or numbers.", False, "surface_hype"),
    ("Unconfirmed gossip about a tech CEO's vacation yacht spotted in Europe.", False, "surface_hype"),
    ("Duplicate translation of an already-covered press release adding zero new facts or local angle.", False, "surface_hype"),
    ("Generic skincare myth claiming lemon juice and baking soda cure acne overnight.", False, "surface_hype"),
    ("Unverified penny-stock tip promising 500% returns by Friday.", False, "surface_hype"),
    ("Automated spam blog post stuffed with AI keywords and broken links.", False, "surface_hype"),
    ("Clickbait video claiming coding is dead forever because of one basic HTML demo.", False, "surface_hype"),
]


def main() -> None:
    import laya

    rows = [
        {
            "state": text,
            "gold": {
                "should_cover": cover,
                "depth_tier": tier,
            },
        }
        for text, cover, tier in TRAINING_ROWS
    ]
    out_dir = Path("/home/laya/.cache/huggingface/creator_brahma_calibrated")
    out_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = out_dir / "training_rows.jsonl"
    with jsonl_path.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")

    # Fit & calibrate using Laya's vegaml engine (threads=1 is 4.9x faster on Qwen3.5 CPU reader)
    agent = laya.Agent(vegaml=True, threads=1)
    report = agent.fit(rows, questions=QUESTIONS, calibrate=True, target_precision=0.90)
    if hasattr(agent, "save"):
        agent.save(str(out_dir / "fitted_agent"))
    (out_dir / "calibration_report.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(json.dumps({"rows": len(rows), "saved_to": str(out_dir), "report": report}, indent=2, default=str))


if __name__ == "__main__":
    main()
