"""Local SDXL + picture-book LoRA + IP-Adapter Plus Face with one attention mask per child.

torch/diffusers are imported lazily so the rest of the package works without the `local` extra.
"""
from PIL import Image

from bookcreator.backends.base import GenerationRequest
from bookcreator.prompts import region_boxes

SDXL_REPO = "stabilityai/stable-diffusion-xl-base-1.0"
LORA_REPO, LORA_FILE = "rajfct/sdxl_ghibli", "sdxl_ghibli.safetensors"
IP_REPO, IP_SUBFOLDER = "h94/IP-Adapter", "sdxl_models"
IP_FILE = "ip-adapter-plus-face_sdxl_vit-h.safetensors"
ENCODER_SUBFOLDER = "models/image_encoder"
STEPS, CFG = 30, 6.0


class SdxlLocalBackend:
    def __init__(self, lora_weight: float = 1.0, ip_scale: float = 0.4):
        self.lora_weight = lora_weight
        self.ip_scale = ip_scale
        self._pipe = None

    def _load(self):
        import torch
        from diffusers import DPMSolverMultistepScheduler, StableDiffusionXLPipeline
        from transformers import CLIPVisionModelWithProjection

        encoder = CLIPVisionModelWithProjection.from_pretrained(
            IP_REPO, subfolder=ENCODER_SUBFOLDER, torch_dtype=torch.float16)
        pipe = StableDiffusionXLPipeline.from_pretrained(
            SDXL_REPO, image_encoder=encoder, torch_dtype=torch.float16, variant="fp16")
        pipe.scheduler = DPMSolverMultistepScheduler.from_config(pipe.scheduler.config, use_karras_sigmas=True)
        pipe.load_ip_adapter(IP_REPO, subfolder=IP_SUBFOLDER, weight_name=IP_FILE)
        pipe.load_lora_weights(LORA_REPO, weight_name=LORA_FILE, adapter_name="style")
        pipe.set_adapters(["style"], adapter_weights=[self.lora_weight])
        pipe.enable_model_cpu_offload()  # needed for 8 GB VRAM
        pipe.vae.enable_tiling()
        self._pipe = pipe

    def generate(self, req: GenerationRequest) -> Image.Image:
        import torch
        from diffusers.image_processor import IPAdapterMaskProcessor

        if self._pipe is None:
            self._load()
        n = len(req.characters)
        masks = []
        for box in region_boxes([c.position for c in req.characters], req.width, req.height):
            m = Image.new("L", (req.width, req.height), 0)
            m.paste(255, box)
            masks.append(m)
        tensor = IPAdapterMaskProcessor().preprocess(masks, height=req.height, width=req.width)
        tensor = [tensor.reshape(1, tensor.shape[0], tensor.shape[2], tensor.shape[3])]
        self._pipe.set_ip_adapter_scale([[self.ip_scale] * n])
        return self._pipe(
            prompt=req.prompt, negative_prompt=req.negative_prompt,
            ip_adapter_image=[[c.face for c in req.characters]],
            cross_attention_kwargs={"ip_adapter_masks": tensor},
            num_inference_steps=STEPS, guidance_scale=CFG, width=req.width, height=req.height,
            generator=torch.Generator("cpu").manual_seed(req.seed),
        ).images[0]
