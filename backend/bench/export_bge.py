"""Offline one-time conversion. Only the exporter needs Torch and Transformers."""

import argparse
import json
import shutil
from pathlib import Path

import torch
from transformers import AutoModel, AutoTokenizer


class Sentence(torch.nn.Module):
    def __init__(self, source):
        super().__init__()
        self.encoder = AutoModel.from_pretrained(
            source, local_files_only=True, use_safetensors=True, attn_implementation="eager"
        )

    def forward(self, input_ids, attention_mask, token_type_ids):
        hidden = self.encoder(input_ids, attention_mask, token_type_ids).last_hidden_state
        return torch.nn.functional.normalize(hidden[:, 0], dim=1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--out", type=Path, default=Path(".state/models/bge-small-zh-v1.5"))
    args = parser.parse_args()
    model = Sentence(args.snapshot).eval()
    tokenizer = AutoTokenizer.from_pretrained(args.snapshot, local_files_only=True)
    samples = ["校验用户的输入", "def validate_input(data):\n    return data is not None", "files/配置.json"]
    fields = ["input_ids", "attention_mask", "token_type_ids"]
    batch = tokenizer(samples, padding=True, return_tensors="pt")
    inputs = tuple(batch[key] for key in fields)
    args.out.mkdir(parents=True, exist_ok=True)
    with torch.no_grad():
        torch.onnx.export(
            model,
            inputs,
            str(args.out / "model.onnx"),
            input_names=fields,
            output_names=["sentence"],
            dynamic_axes={**{k: {0: "batch", 1: "tokens"} for k in fields}, "sentence": {0: "batch"}},
            opset_version=17,
            dynamo=False,
        )
        check = {"texts": samples, "expected": model(*inputs).tolist()}
    shutil.copyfile(args.snapshot / "tokenizer.json", args.out / "tokenizer.json")
    (args.out / "reference.json").write_text(json.dumps(check), encoding="utf8")
    print(args.out)


if __name__ == "__main__":
    main()
