// AURA-X5 Stateless Local LLM Worker for Multi-Source Long-Term Memory Management.
// Links directly against RDK X5's NEON/ARM_FMA/LLAMAFILE-optimized libllama.so.
//
// Key design advantages over ROS2 `hobot_llamacpp`:
//   1. Stateless per-request execution: clears KV cache back to the cached system prompt
//      prefix [0..prefix_len) before each request, eliminating context bloat & pollution.
//   2. System-prompt KV prefix caching: evaluates the fixed memory system prompt ONCE
//      and reuses its KV state across hundreds of consecutive memory extractions.
//   3. Exact EOG/EOS termination: stops immediately on <|im_end|>, zero ROS2 silence wait.
//   4. mmap=true shares read-only Qwen2.5-1.5B weights with Linux page cache.
//   5. Clean NDJSON stdin/stdout protocol so Python/HTTP services can drive it reliably.

#include "llama.h"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <string>
#include <vector>

namespace {

// Minimal, strict JSON helpers for our flat NDJSON worker protocol.
std::string json_escape(const std::string & s) {
    std::string out;
    out.reserve(s.size() + 16);
    for (unsigned char c : s) {
        switch (c) {
            case '"':  out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\b': out += "\\b"; break;
            case '\f': out += "\\f"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (c < 0x20) {
                    char buf[8];
                    std::snprintf(buf, sizeof(buf), "\\u%04x", c);
                    out += buf;
                } else {
                    out.push_back(static_cast<char>(c));
                }
        }
    }
    return out;
}

bool extract_json_string(const std::string & line, const std::string & key, std::string & out) {
    const std::string pattern = "\"" + key + "\"";
    size_t pos = line.find(pattern);
    if (pos == std::string::npos) return false;
    pos = line.find(':', pos + pattern.size());
    if (pos == std::string::npos) return false;
    pos++;
    while (pos < line.size() && (line[pos] == ' ' || line[pos] == '\t')) pos++;
    if (pos >= line.size() || line[pos] != '"') return false;
    pos++;
    std::string val;
    while (pos < line.size()) {
        char c = line[pos++];
        if (c == '"') {
            out = std::move(val);
            return true;
        }
        if (c == '\\' && pos < line.size()) {
            char esc = line[pos++];
            switch (esc) {
                case '"':  val.push_back('"'); break;
                case '\\': val.push_back('\\'); break;
                case '/':  val.push_back('/'); break;
                case 'b':  val.push_back('\b'); break;
                case 'f':  val.push_back('\f'); break;
                case 'n':  val.push_back('\n'); break;
                case 'r':  val.push_back('\r'); break;
                case 't':  val.push_back('\t'); break;
                case 'u': {
                    if (pos + 4 <= line.size()) {
                        unsigned int cp = 0;
                        if (std::sscanf(line.substr(pos, 4).c_str(), "%4x", &cp) == 1) {
                            pos += 4;
                            if (cp < 0x80) {
                                val.push_back(static_cast<char>(cp));
                            } else if (cp < 0x800) {
                                val.push_back(static_cast<char>(0xC0 | (cp >> 6)));
                                val.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
                            } else {
                                val.push_back(static_cast<char>(0xE0 | (cp >> 12)));
                                val.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
                                val.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
                            }
                        }
                    }
                    break;
                }
                default: val.push_back(esc); break;
            }
        } else {
            val.push_back(c);
        }
    }
    return false;
}

int extract_json_int(const std::string & line, const std::string & key, int fallback) {
    const std::string pattern = "\"" + key + "\"";
    size_t pos = line.find(pattern);
    if (pos == std::string::npos) return fallback;
    pos = line.find(':', pos + pattern.size());
    if (pos == std::string::npos) return fallback;
    pos++;
    while (pos < line.size() && (line[pos] == ' ' || line[pos] == '\t')) pos++;
    char * endp = nullptr;
    long v = std::strtol(line.c_str() + pos, &endp, 10);
    return (endp != line.c_str() + pos) ? static_cast<int>(v) : fallback;
}

float extract_json_float(const std::string & line, const std::string & key, float fallback) {
    const std::string pattern = "\"" + key + "\"";
    size_t pos = line.find(pattern);
    if (pos == std::string::npos) return fallback;
    pos = line.find(':', pos + pattern.size());
    if (pos == std::string::npos) return fallback;
    pos++;
    while (pos < line.size() && (line[pos] == ' ' || line[pos] == '\t')) pos++;
    char * endp = nullptr;
    float v = std::strtof(line.c_str() + pos, &endp);
    return (endp != line.c_str() + pos) ? v : fallback;
}

std::vector<llama_token> tokenize_text(const llama_vocab * vocab, const std::string & text, bool add_special) {
    int32_t est = static_cast<int32_t>(text.size()) + 16;
    std::vector<llama_token> tokens(est);
    int32_t n = llama_tokenize(vocab, text.c_str(), static_cast<int32_t>(text.size()),
                               tokens.data(), static_cast<int32_t>(tokens.size()),
                               add_special, true);
    if (n < 0) {
        tokens.resize(static_cast<size_t>(-n) + 4);
        n = llama_tokenize(vocab, text.c_str(), static_cast<int32_t>(text.size()),
                           tokens.data(), static_cast<int32_t>(tokens.size()),
                           add_special, true);
    }
    if (n < 0) return {};
    tokens.resize(static_cast<size_t>(n));
    return tokens;
}

bool decode_chunked(llama_context * ctx, const std::vector<llama_token> & tokens, int32_t n_batch) {
    size_t offset = 0;
    while (offset < tokens.size()) {
        int32_t chunk = static_cast<int32_t>(std::min<size_t>(tokens.size() - offset, static_cast<size_t>(n_batch)));
        llama_batch batch = llama_batch_get_one(const_cast<llama_token *>(tokens.data() + offset), chunk);
        if (llama_decode(ctx, batch) != 0) {
            return false;
        }
        offset += static_cast<size_t>(chunk);
    }
    return true;
}

void silent_log_callback(ggml_log_level level, const char * text, void *) {
    if (level == GGML_LOG_LEVEL_ERROR) {
        std::fputs(text, stderr);
    }
}

}  // namespace

int main(int argc, char ** argv) {
    std::string model_path = "/opt/aura_x5/models/Qwen2.5-1.5B-Instruct-Q4_K_M.gguf";
    int32_t n_ctx = 1536;
    int32_t n_batch = 512;
    int32_t n_threads = 6;
    int32_t n_threads_batch = 8;

    for (int i = 1; i < argc; ++i) {
        std::string arg = argv[i];
        if (arg == "--model" && i + 1 < argc) model_path = argv[++i];
        else if (arg == "--ctx" && i + 1 < argc) n_ctx = std::max(512, std::atoi(argv[++i]));
        else if (arg == "--threads" && i + 1 < argc) n_threads = std::max(1, std::atoi(argv[++i]));
        else if (arg == "--threads-batch" && i + 1 < argc) n_threads_batch = std::max(1, std::atoi(argv[++i]));
    }

    llama_log_set(silent_log_callback, nullptr);
    llama_backend_init();

    auto t_load0 = std::chrono::steady_clock::now();
    llama_model_params mparams = llama_model_default_params();
    mparams.use_mmap = true;
    mparams.use_mlock = false;
    llama_model * model = llama_model_load_from_file(model_path.c_str(), mparams);
    if (!model) {
        std::cout << "{\"event\":\"error\",\"error\":\"failed_to_load_model\"}\n" << std::flush;
        return 1;
    }

    llama_context_params cparams = llama_context_default_params();
    cparams.n_ctx = static_cast<uint32_t>(n_ctx);
    cparams.n_batch = static_cast<uint32_t>(n_batch);
    cparams.n_ubatch = static_cast<uint32_t>(n_batch);
    cparams.n_threads = n_threads;
    cparams.n_threads_batch = n_threads_batch;
    llama_context * ctx = llama_init_from_model(model, cparams);
    if (!ctx) {
        llama_model_free(model);
        std::cout << "{\"event\":\"error\",\"error\":\"failed_to_init_context\"}\n" << std::flush;
        return 1;
    }

    const llama_vocab * vocab = llama_model_get_vocab(model);
    auto load_ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t_load0).count();

    std::printf(
        "{\"event\":\"ready\",\"model\":\"%s\",\"n_ctx\":%d,\"n_threads\":%d,\"load_ms\":%.1f}\n",
        json_escape(model_path).c_str(), n_ctx, n_threads, load_ms);
    std::fflush(stdout);

    std::string cached_system;
    int32_t cached_prefix_tokens = 0;

    std::string line;
    while (std::getline(std::cin, line)) {
        if (line.empty()) continue;

        std::string req_id = "req";
        std::string sys_prompt;
        std::string user_prompt;
        std::string req_mode = "generate";
        std::string choices_csv;
        extract_json_string(line, "id", req_id);
        extract_json_string(line, "system", sys_prompt);
        extract_json_string(line, "mode", req_mode);
        extract_json_string(line, "choices", choices_csv);
        if (!extract_json_string(line, "prompt", user_prompt) || user_prompt.empty()) {
            std::printf("{\"id\":\"%s\",\"ok\":false,\"error\":\"missing_prompt\"}\n", json_escape(req_id).c_str());
            std::fflush(stdout);
            continue;
        }
        int max_tokens = std::clamp(extract_json_int(line, "max_tokens", 120), 16, 512);
        float temp = std::clamp(extract_json_float(line, "temp", 0.1f), 0.0f, 1.5f);

        auto t0 = std::chrono::steady_clock::now();

        // System-prompt KV prefix caching
        int32_t reused_tokens = 0;
        if (sys_prompt != cached_system || cached_prefix_tokens <= 0) {
            llama_kv_cache_clear(ctx);
            cached_system = sys_prompt;
            cached_prefix_tokens = 0;
            if (!sys_prompt.empty()) {
                std::string sys_block = "<|im_start|>system\n" + sys_prompt + "<|im_end|>\n";
                auto sys_toks = tokenize_text(vocab, sys_block, false);
                if (static_cast<int32_t>(sys_toks.size()) < n_ctx - 256) {
                    if (decode_chunked(ctx, sys_toks, n_batch)) {
                        cached_prefix_tokens = static_cast<int32_t>(sys_toks.size());
                    } else {
                        llama_kv_cache_clear(ctx);
                        cached_system.clear();
                    }
                }
            }
        } else {
            // Keep [0, cached_prefix_tokens) intact in KV cache, discard everything after.
            if (!llama_kv_cache_seq_rm(ctx, 0, cached_prefix_tokens, -1)) {
                llama_kv_cache_clear(ctx);
                cached_system.clear();
                cached_prefix_tokens = 0;
            } else {
                reused_tokens = cached_prefix_tokens;
            }
        }

        // Tokenize user turn and enforce strict context budget
        std::string user_head = "<|im_start|>user\n";
        std::string user_tail = "<|im_end|>\n<|im_start|>assistant\n";
        auto head_toks = tokenize_text(vocab, user_head, false);
        auto body_toks = tokenize_text(vocab, user_prompt, false);
        auto tail_toks = tokenize_text(vocab, user_tail, false);

        int32_t max_body = n_ctx - cached_prefix_tokens - static_cast<int32_t>(head_toks.size() + tail_toks.size()) - max_tokens - 16;
        if (max_body < 32) {
            std::printf("{\"id\":\"%s\",\"ok\":false,\"error\":\"ctx_budget_exceeded\"}\n", json_escape(req_id).c_str());
            std::fflush(stdout);
            continue;
        }
        bool truncated = false;
        if (static_cast<int32_t>(body_toks.size()) > max_body) {
            body_toks.resize(static_cast<size_t>(max_body));
            truncated = true;
        }

        std::vector<llama_token> turn_toks;
        turn_toks.reserve(head_toks.size() + body_toks.size() + tail_toks.size());
        turn_toks.insert(turn_toks.end(), head_toks.begin(), head_toks.end());
        turn_toks.insert(turn_toks.end(), body_toks.begin(), body_toks.end());
        turn_toks.insert(turn_toks.end(), tail_toks.begin(), tail_toks.end());

        if (!decode_chunked(ctx, turn_toks, n_batch)) {
            llama_kv_cache_clear(ctx);
            cached_system.clear();
            cached_prefix_tokens = 0;
            std::printf("{\"id\":\"%s\",\"ok\":false,\"error\":\"prefill_decode_failed\"}\n", json_escape(req_id).c_str());
            std::fflush(stdout);
            continue;
        }
        auto t_prefill = std::chrono::steady_clock::now();

        // LLM2Jev Prefill-only decision mode: 0 decode steps, exact softmax over candidate choice tokens.
        if (req_mode == "decide" && !choices_csv.empty()) {
            const float * logits = llama_get_logits_ith(ctx, -1);
            int32_t n_vocab = llama_vocab_n_tokens(vocab);
            std::vector<std::string> labels;
            std::vector<float> raw_scores;
            size_t start = 0;
            while (start <= choices_csv.size()) {
                size_t comma = choices_csv.find(',', start);
                std::string lbl = (comma == std::string::npos)
                    ? choices_csv.substr(start)
                    : choices_csv.substr(start, comma - start);
                if (!lbl.empty()) {
                    auto ctoks = tokenize_text(vocab, lbl, false);
                    float score = -1e9f;
                    if (!ctoks.empty() && ctoks[0] >= 0 && ctoks[0] < n_vocab && logits != nullptr) {
                        score = logits[ctoks[0]];
                    }
                    labels.push_back(lbl);
                    raw_scores.push_back(score);
                }
                if (comma == std::string::npos) break;
                start = comma + 1;
            }
            if (labels.empty()) {
                std::printf("{\"id\":\"%s\",\"ok\":false,\"error\":\"empty_choices\"}\n", json_escape(req_id).c_str());
                std::fflush(stdout);
                continue;
            }
            float max_s = *std::max_element(raw_scores.begin(), raw_scores.end());
            double sum_exp = 0.0;
            std::vector<double> probs(labels.size(), 0.0);
            for (size_t i = 0; i < labels.size(); ++i) {
                probs[i] = std::exp(static_cast<double>(raw_scores[i] - max_s));
                sum_exp += probs[i];
            }
            size_t best_idx = 0;
            for (size_t i = 0; i < labels.size(); ++i) {
                probs[i] = (sum_exp > 0.0) ? (probs[i] / sum_exp) : (1.0 / labels.size());
                if (probs[i] > probs[best_idx]) best_idx = i;
            }
            std::string probs_json = "{";
            for (size_t i = 0; i < labels.size(); ++i) {
                if (i > 0) probs_json += ",";
                char pbuf[64];
                std::snprintf(pbuf, sizeof(pbuf), "\"%s\":%.4f", json_escape(labels[i]).c_str(), probs[i]);
                probs_json += pbuf;
            }
            probs_json += "}";
            auto t_end = std::chrono::steady_clock::now();
            double prefill_ms = std::chrono::duration<double, std::milli>(t_prefill - t0).count();
            double total_ms = std::chrono::duration<double, std::milli>(t_end - t0).count();
            std::printf(
                "{\"id\":\"%s\",\"ok\":true,\"mode\":\"decide\",\"choice\":\"%s\",\"confidence\":%.4f,\"probs\":%s,\"prompt_tokens\":%zu,\"cached_tokens\":%d,\"prefill_ms\":%.1f,\"total_ms\":%.1f}\n",
                json_escape(req_id).c_str(),
                json_escape(labels[best_idx]).c_str(),
                probs[best_idx],
                probs_json.c_str(),
                turn_toks.size(),
                reused_tokens,
                prefill_ms,
                total_ms);
            std::fflush(stdout);
            continue;
        }

        // Build lightweight deterministic sampler
        llama_sampler_chain_params sparams = llama_sampler_chain_default_params();
        llama_sampler * smpl = llama_sampler_chain_init(sparams);
        llama_sampler_chain_add(smpl, llama_sampler_init_penalties(64, 1.08f, 0.0f, 0.0f));
        if (temp <= 0.01f) {
            llama_sampler_chain_add(smpl, llama_sampler_init_greedy());
        } else {
            llama_sampler_chain_add(smpl, llama_sampler_init_top_k(20));
            llama_sampler_chain_add(smpl, llama_sampler_init_top_p(0.90f, 1));
            llama_sampler_chain_add(smpl, llama_sampler_init_temp(temp));
            llama_sampler_chain_add(smpl, llama_sampler_init_dist(42));
        }

        std::string generated;
        int32_t n_gen = 0;
        char piece_buf[256];
        for (int32_t step = 0; step < max_tokens; ++step) {
            llama_token tok = llama_sampler_sample(smpl, ctx, -1);
            if (llama_vocab_is_eog(vocab, tok)) {
                break;
            }
            int32_t plen = llama_token_to_piece(vocab, tok, piece_buf, sizeof(piece_buf), 0, false);
            if (plen > 0) {
                generated.append(piece_buf, static_cast<size_t>(plen));
            }
            n_gen++;
            llama_batch next_b = llama_batch_get_one(&tok, 1);
            if (llama_decode(ctx, next_b) != 0) {
                break;
            }
        }
        llama_sampler_free(smpl);

        auto t_end = std::chrono::steady_clock::now();
        double prefill_ms = std::chrono::duration<double, std::milli>(t_prefill - t0).count();
        double gen_ms = std::chrono::duration<double, std::milli>(t_end - t_prefill).count();
        double total_ms = std::chrono::duration<double, std::milli>(t_end - t0).count();

        std::printf(
            "{\"id\":\"%s\",\"ok\":true,\"text\":\"%s\",\"prompt_tokens\":%zu,\"cached_tokens\":%d,\"gen_tokens\":%d,\"truncated\":%s,\"prefill_ms\":%.1f,\"gen_ms\":%.1f,\"total_ms\":%.1f}\n",
            json_escape(req_id).c_str(),
            json_escape(generated).c_str(),
            turn_toks.size(),
            reused_tokens,
            n_gen,
            truncated ? "true" : "false",
            prefill_ms,
            gen_ms,
            total_ms);
        std::fflush(stdout);
    }

    llama_free(ctx);
    llama_model_free(model);
    llama_backend_free();
    return 0;
}
