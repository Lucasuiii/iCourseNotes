"""LLM-based course lecture summarization with a versioned prompt file."""

import os
import time
import json
from pathlib import Path

from openai import OpenAI

from src.runtime import config
from src.ai import desktop_api
from src.ai.agy_provider import AgyVisionClient, is_agy_enabled, normalize_agy_model, summarize_with_agy
from src.ai.tavily_enrichment import enrich_summary
from src.ai.asr_review import review_windows
from src.ai.course_glossary import course_terms, terminology_reference
from src.ai.summary_prompts import assemble_summary_prompt, load_contract


def load_system_prompt(
    path: str | Path | None = None,
    *,
    course_id: str | None = None,
    course_title: str | None = None,
) -> str:
    """Load the summary system prompt from a custom file or the three-layer builder.

    When ``path`` is omitted, ``System Contract > Course Instructions > Personal
    Profile`` are assembled from the immutable contract plus the user's shared
    prompt configuration.  Missing or empty prompts fail closed instead of
    silently sending the model an ungoverned request.
    """
    if path is not None:
        prompt_path = Path(path)
        prompt = prompt_path.read_text(encoding="utf-8").strip()
        if not prompt:
            raise ValueError(f"Summary prompt is empty: {prompt_path}")
        return prompt
    prompt = assemble_summary_prompt(course_id=course_id, course_title=course_title).strip()
    if not prompt:
        raise ValueError("Summary prompt is empty")
    return prompt


class Summarizer:
    """Course lecture summarizer with multi-provider fallback.

    Iterates config.MODEL_PROVIDERS in declared order. Within each provider,
    tries each model in declared order. Returns the first successful result.
    Setting only DASHSCOPE_API_KEY still works because the default
    MODEL_PROVIDERS list ships a modelscope entry that reads it.
    """

    def __init__(self, *, course_id: str | None = None, course_title: str | None = None):
        self._base_course_id = course_id
        self._base_course_title = course_title
        self.system_prompt = load_system_prompt(course_id=course_id, course_title=course_title)
        self._default_system_prompt = self.system_prompt
        self.use_agy = is_agy_enabled()
        custom = desktop_api.route('summary')
        if custom:
            client, model = custom
            self.use_agy = False
            self.providers = [{'name': client.protocol, 'models': [model]}]
            self._clients = {client.protocol: client}
            return
        self.providers = config.resolve_model_providers()
        if not self.providers and not self.use_agy:
            raise ValueError(
                "No model provider available. "
                "Set at least one provider's API key (e.g. DASHSCOPE_API_KEY) "
                "or enable local Antigravity (AGY_ENABLED=true)."
            )
        self._clients = {
            p["name"]: OpenAI(api_key=p["api_key"], base_url=p["base_url"])
            for p in self.providers
        }

    def system_prompt_for(self, course_id: str | None = None, course_title: str | None = None) -> str:
        """Resolve the effective system prompt for a lecture, respecting manual overrides."""
        default_prompt = getattr(self, "_default_system_prompt", None)
        if default_prompt is None or self.system_prompt != default_prompt:
            return self.system_prompt
        if course_id is None and getattr(self, "_base_course_id", None) is None:
            return self.system_prompt
        if course_id == getattr(self, "_base_course_id", None) and not course_title:
            course_title = self._base_course_title
        return load_system_prompt(course_id=course_id, course_title=course_title)

    def configuration(self, task: str, *, course_id: str | None = None,
                      course_title: str | None = None, system_prompt: str | None = None) -> dict:
        """Secret-free identity inputs for one generation task.

        Downstream reuse compares these structures: a new summary model keeps
        the transcript, while a new review model keeps the generated summary.
        """
        import hashlib

        from src.engine.manifest import provider_configuration

        def sha(text: str) -> str:
            return hashlib.sha256(text.encode('utf-8')).hexdigest()

        def providers():
            rows = []
            for provider in getattr(self, 'providers', []) or []:
                if isinstance(provider, dict):
                    rows.append(provider)
            return rows

        def agy():
            enabled = bool(getattr(self, 'use_agy', False))
            return enabled, normalize_agy_model(os.environ.get('AGY_MODEL')) if enabled else None

        def fallback(providers_list):
            enabled, model = agy()
            return provider_configuration(agy_enabled=enabled, agy_model=model,
                                          providers=providers_list)

        def route(task_name):
            from src.ai import desktop_api
            snapshot = desktop_api.route_snapshot(task_name)
            if snapshot is None:
                return None
            return provider_configuration(routes={task_name: snapshot})['routes'][task_name]

        output = {'task': task}
        if task == 'summary':
            direct = route('summary')
            output['route'] = direct
            if direct is None:
                fallback_config = fallback(providers())
                output.update(use_agy=fallback_config['agy_enabled'],
                              agy_model=fallback_config['agy_model'],
                              providers=fallback_config['providers'])
            output['prompt_sha256'] = sha(system_prompt or self.system_prompt_for(course_id, course_title))
            output['contract_sha256'] = sha(load_contract())
            figures = os.environ.get('SUMMARY_FIGURES', 'true').lower() == 'true'
            output['figures_enabled'] = figures
            output['automatic_terms'] = os.environ.get('AUTO_COURSE_TERMS', '').lower() == 'true'
            if figures:
                from src.pipeline import summary_figures
                output['figure_guidance_sha256'] = sha(summary_figures.WINDOW_GUIDANCE)
            return output
        if task in ('review', 'figures'):
            direct = route('review' if task == 'review' else 'vision')
            if direct is None and task == 'review':
                direct = route('vision')
            output['route'] = direct
            if direct is None:
                fallback_config = fallback(providers())
                has_deepseek = any(p.get('name') == 'deepseek' for p in fallback_config['providers'])
                output.update(use_agy=fallback_config['agy_enabled'],
                              agy_model=fallback_config['agy_model'],
                              providers=fallback_config['providers'],
                              fallback=('deepseek_vision' if has_deepseek
                                        else 'antigravity' if fallback_config['agy_enabled'] else 'unavailable'))
                if has_deepseek:
                    output['vision_model'] = config.HOMEWORK_VISION_MODEL
            if task == 'review':
                from src.pipeline import summary_review
                output['prompts'] = [sha(summary_review.THEORY_PROMPT),
                                     sha(summary_review.PROMPT),
                                     sha(summary_review.REVISION_PROMPT)]
            else:
                from src.pipeline import summary_figures
                output['prompt_sha256'] = sha(summary_figures.PROMPT)
            return output
        if task == 'transcript':
            direct = route('transcript')
            output['route'] = direct
            if direct is None:
                first = next((p for p in providers() if p.get('models')), None)
                if first:
                    output['fallback'] = {'name': first.get('name'), 'base_url': first.get('base_url'),
                                          'model': first['models'][0]}
            from src.ai import asr_review
            output['prompt_sha256'] = sha(getattr(asr_review, 'PROMPT', ''))
            return output
        raise ValueError('Unknown model configuration task')

    def _call_llm(self, client: OpenAI, model: str,
                  title: str, content: str, *, figure_guidance: str = "",
                  course_id: str | None = None, system_prompt: str | None = None) -> str:
        t0 = time.time()
        system_prompt = system_prompt or self.system_prompt_for(course_id, title)
        response = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system_prompt + figure_guidance},
                {
                    "role": "user",
                    "content": (
                        f"以下是课程《{title}》的原始材料。请沿能够确认"
                        "的授课脉络，将其整理为详细、连贯、适合复习的"
                        "课程笔记。\n\n"
                        f"<course_material>\n{content}\n</course_material>"
                        + terminology_reference(title)
                    ),
                },
            ],
            temperature=0.2,
            timeout=180,
        )
        if not response.choices:
            raise ValueError("API returned empty choices — likely content filter or quota exceeded")
        result = response.choices[0].message.content
        elapsed = time.time() - t0
        # Token usage helps explain run cost — every provider's billing is
        # token-based, and rate-limit decisions key off prompt size much
        # more than character count.  Some providers (OpenAI-compatible)
        # leave usage None on streaming or error paths, so fall back to a
        # plain "no usage" line so the summary still prints.
        usage = getattr(response, "usage", None)
        if usage is not None:
            print(
                f"[Summarizer] Done ({model}): "
                f"{len(content)} chars input → {len(result)} chars output"
                f" in {elapsed:.0f}s "
                f"(tokens: prompt={getattr(usage,'prompt_tokens','?')}, "
                f"completion={getattr(usage,'completion_tokens','?')})"
            )
        else:
            print(
                f"[Summarizer] Done ({model}): {len(content)} chars input"
                f" → {len(result)} chars output in {elapsed:.0f}s"
            )
        return result

    def summarize(self, title: str, content: str, *, figure_guidance: str = "",
                  course_id: str | None = None, system_prompt: str | None = None) -> tuple[str, str]:
        """Summarize lecture, trying providers in MODEL_PROVIDERS order.

        Returns (summary, model_used) where model_used is "{provider}/{model}".

        Raises:
            RuntimeError: if all providers/models fail.
        """
        if not content or not content.strip():
            return ("（内容为空）", "")

        system_prompt = system_prompt or self.system_prompt_for(course_id, title)
        errors = []
        if getattr(self, "use_agy", False):
            prompt = (
                f"{system_prompt}{figure_guidance}\n\n"
                f"以下是课程《{title}》的原始材料。请沿能够确认的授课脉络，"
                "将其整理为详细、连贯、适合复习的课程笔记。直接输出完整 Markdown 正文，"
                "不要包裹在最外层代码块中。\n\n"
                f"<course_material>\n{content}\n</course_material>"
                + terminology_reference(title)
            )
            try:
                return summarize_with_agy(prompt)
            except Exception as e:
                print(f"[Summarizer] antigravity failed: {type(e).__name__}: {e}")
                errors.append(f"antigravity: {e}")

        for provider in self.providers:
            client = self._clients[provider["name"]]
            for model in provider["models"]:
                model_id = f"{provider['name']}/{model}"
                try:
                    result = self._call_llm(
                        client, model, title, content,
                        figure_guidance=figure_guidance, system_prompt=system_prompt,
                    )
                    result = enrich_summary(
                        result,
                        api_key=config.TAVILY_API_KEY,
                        client=client,
                        model=model,
                    )
                    return (result, model_id)
                except Exception as e:
                    print(f"[Summarizer] {model_id} failed: "
                          f"{type(e).__name__}")
                    errors.append(f"{model_id}: {e}")

        raise RuntimeError(
            "All LLM models failed:\n" + "\n".join(errors)
        )

    def find_unclear_windows(self, windows: list[dict], ppt_pages: list[dict],
                             excluded: set[tuple[int, int]],
                             *, course_title: str = "", terms: list[str] | None = None) -> list[dict]:
        """One optional review call, using the existing first provider/model."""
        if not self.providers:
            return []
        provider = self.providers[0]
        try:
            return review_windows(
                *(desktop_api.route('transcript') or (self._clients[provider["name"]], provider["models"][0])),
                windows, ppt_pages, excluded,
                disable_thinking=provider["name"] == "deepseek",
                terms=terms if terms is not None else course_terms(course_title),
            )
        except Exception as exc:
            print(f"[ASR review] Unavailable ({type(exc).__name__}); "
                  "keeping local transcription.")
            return []

    def homework_image_reader(self, ledger, checkpoint):
        route = self.summary_figure_client()
        if route is None:
            return None
        import threading
        from src.ai.homework_vision import read_images
        client, model = route
        lock = threading.Lock()  # cues of one lecture may be read concurrently
        return lambda frames: read_images(client, model, frames, ledger, checkpoint, lock)

    def summary_figure_client(self):
        if custom := desktop_api.route('vision'):
            return custom
        if any(p['name'] == 'deepseek' for p in self.providers):
            return self._clients['deepseek'], config.HOMEWORK_VISION_MODEL
        if getattr(self, 'use_agy', False):
            model = normalize_agy_model(os.environ.get('AGY_MODEL'))
            return AgyVisionClient(model=model), f'antigravity/{model}'
        return None

    def summary_review_client(self):
        return desktop_api.route('review') or self.summary_figure_client()

    def summarize_with_keywords(self, title, content, sources, terms, *, figure_guidance="",
                                course_id: str | None = None, system_prompt: str | None = None):
        """One summary request also returns separately validated keyword metadata.

        When AGY is enabled, requests structured summary+keywords JSON first and
        applies the same ``validated_keywords`` evidence filter; if AGY fails,
        falls back to configured cloud providers in order.
        """
        from src.ai.agy_provider import AgyProviderError
        from src.ai.automatic_glossary import INSTRUCTION, validated_keywords
        from src.pipeline.summary_review import loads_model_json

        system_prompt = system_prompt or self.system_prompt_for(course_id, title)

        payload = json.dumps({
            'course': title,
            'material': content,
            'evidence_sources': {
                'asr': 'material中的ASR/转写原文',
                'ppt': 'material中的PPT/OCR原文',
                'cloud': sources.get('cloud', []),
            },
            'historical_terms': terms[:30],
        }, ensure_ascii=False)
        errors = []
        if getattr(self, 'use_agy', False):
            agy_prompt = (
                f"{system_prompt}\n\n{INSTRUCTION}{figure_guidance}\n\n"
                '最终回复请严格只输出一个合法 JSON 对象（不要加解释性前后缀）。\n\n'
                f"{payload}"
            )
            try:
                raw_json, model_id = summarize_with_agy(agy_prompt, extract_json=True)
                data = loads_model_json(raw_json)
                summary = data.get('summary')
                if not isinstance(summary, str) or not summary.strip():
                    raise ValueError('Empty structured summary')
                keywords = validated_keywords(data.get('keywords', []), sources, summary)
                return summary.strip(), model_id, keywords
            except Exception as error:
                print(f"[Summarizer] antigravity structured summary failed: {type(error).__name__}: {error}")
                errors.append(type(error).__name__)
                if not self.providers and not isinstance(error, AgyProviderError):
                    # In AGY-only mode, if agy returned prose instead of JSON,
                    # fall back once to plain summarization without inventing keywords.
                    try:
                        summary, model_id = self.summarize(
                            title, content, figure_guidance=figure_guidance, system_prompt=system_prompt,
                        )
                        return summary, model_id, []
                    except Exception as plain_error:
                        errors.append(type(plain_error).__name__)
        for provider in self.providers:
            client=self._clients[provider['name']]
            for model in provider['models']:
                try:
                    options = ({'extra_body':{'thinking':{'type':'enabled'}},
                                'reasoning_effort':'high'}
                               if provider['name']=='deepseek' else {})
                    response=client.chat.completions.create(model=model,
                        messages=[{'role':'system','content':system_prompt+'\n\n'+INSTRUCTION+figure_guidance},
                                  {'role':'user','content':payload}],
                        response_format={'type':'json_object'},timeout=600,**options)
                    if not response.choices or response.choices[0].finish_reason!='stop':
                        raise ValueError('Incomplete structured summary')
                    data=loads_model_json(response.choices[0].message.content)
                    summary=data.get('summary')
                    if not isinstance(summary,str) or not summary.strip():
                        raise ValueError('Empty structured summary')
                    keywords=validated_keywords(data.get('keywords',[]),sources,summary)
                    summary=enrich_summary(summary,api_key=config.TAVILY_API_KEY,client=client,model=model)
                    return summary, f"{provider['name']}/{model}", keywords
                except Exception as error:
                    errors.append(type(error).__name__)
        raise RuntimeError('Structured summary failed: '+','.join(errors))
