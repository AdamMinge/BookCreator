"""Lazy SDXL generation with optional approved face references."""
import io
import secrets

from PIL import Image

from bookcreator.core.generation import Capabilities, GenerationError, ImageRequest, ImageResult
from bookcreator.core.models import LocalSettings


def local_inputs(request: ImageRequest) -> dict:
    Capabilities.for_provider("local").validate(request)
    references = sorted(request.references, key=lambda r: r.x)
    n = len(references)
    return {"references": references, "boxes": [
        (i * request.width // n, 0, (i + 1) * request.width // n, request.height) for i in range(n)]}


class LocalImages:
    def __init__(self):
        self._pipe = None
        self._config = None
        self._conditioned = False

    def _load(self, options: LocalSettings):
        try:
            import torch
            from diffusers import StableDiffusionXLPipeline, DPMSolverMultistepScheduler
        except ImportError as e:
            raise GenerationError("Install the local image dependencies (uv sync --extra local) or choose OpenAI") from e
        if not torch.cuda.is_available():
            raise GenerationError("Local SDXL requires a CUDA GPU; choose OpenAI on this device")
        self._pipe = StableDiffusionXLPipeline.from_pretrained(options.model, torch_dtype=torch.float16, variant="fp16")
        self._pipe.scheduler = DPMSolverMultistepScheduler.from_config(self._pipe.scheduler.config, use_karras_sigmas=True)
        if options.lora_repo and options.lora_file:
            self._pipe.load_lora_weights(options.lora_repo, weight_name=options.lora_file, adapter_name="style")
            self._pipe.set_adapters(["style"], adapter_weights=[options.lora_weight])
        self._pipe.enable_model_cpu_offload()
        self._pipe.vae.enable_tiling()
        self._config = options.model_dump()
        self._conditioned = False

    def generate(self, request: ImageRequest) -> ImageResult:
        data = local_inputs(request)
        options = LocalSettings.model_validate(request.options)
        if self._pipe is None or self._config != options.model_dump():
            self.release()
            self._load(options)
        import torch
        from diffusers.image_processor import IPAdapterMaskProcessor
        pipe = self._pipe
        extra = {}
        if data["references"]:
            if not self._conditioned:
                pipe.load_ip_adapter("h94/IP-Adapter", subfolder="sdxl_models",
                                     weight_name="ip-adapter-plus-face_sdxl_vit-h.safetensors",
                                     image_encoder_folder="models/image_encoder")
                self._conditioned = True
            images, masks = [], []
            for ref, box in zip(data["references"], data["boxes"]):
                with Image.open(ref.path) as image:
                    images.append(image.convert("RGB"))
                mask = Image.new("L", (request.width, request.height), 0)
                mask.paste(255, box)
                masks.append(mask)
            tensor = IPAdapterMaskProcessor().preprocess(masks, height=request.height, width=request.width)
            tensor = tensor.reshape(1, tensor.shape[0], tensor.shape[2], tensor.shape[3])
            pipe.set_ip_adapter_scale([[options.reference_strength] * len(images)])
            extra = {"ip_adapter_image": [images], "cross_attention_kwargs": {"ip_adapter_masks": [tensor]}}
        elif self._conditioned:
            pipe.unload_ip_adapter()
            self._conditioned = False
        seed = request.seed if request.seed is not None else secrets.randbelow(2**31)
        prompt = (options.lora_trigger + ", " if options.lora_repo else "") + request.prompt
        result = pipe(prompt=prompt, negative_prompt=request.negative,
                      width=request.width, height=request.height, num_inference_steps=options.steps,
                      guidance_scale=options.guidance, generator=torch.Generator("cpu").manual_seed(seed), **extra).images[0]
        out = io.BytesIO()
        result.save(out, format="PNG")
        return ImageResult(out.getvalue(), {"provider": "local", "model": options.model,
                            "settings": options.model_dump(), "seed": seed, "dimensions": list(result.size)})

    def release(self):
        if self._pipe is not None:
            self._pipe = None
            import gc
            import torch
            gc.collect()
            torch.cuda.empty_cache()
        self._conditioned = False
