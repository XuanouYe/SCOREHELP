"""Load Marker once; checkpoint each physical PDF page without remote LLM calls."""
import argparse
import importlib.metadata
from pathlib import Path
from scorehelp.core.lifecycle import digest, local, read, validate_inputs, write


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('project', type=Path)
    args = parser.parse_args()
    root = args.project.resolve()
    validate_inputs(root)
    book = read(root / 'book.json')
    version = importlib.metadata.version('marker-pdf')
    # Do not mix raw pages produced by different OCR implementations on resume.
    previous = root / 'ocr-engine.json'
    engine = {'name': 'marker-pdf', 'version': version, 'force_ocr': True, 'use_llm': False}
    if previous.exists() and read(previous) != engine:
        raise ValueError('OCR 引擎版本改变；使用新任务，不能混用旧页检查点')
    write(previous, engine)
    from marker.converters.pdf import PdfConverter
    from marker.models import create_model_dict
    from marker.output import save_output
    models = None
    for page in book['pages']:
        number = page['number']
        raw = local(root, page['raw'])
        checkpoint = raw.parent / 'complete.json'
        if checkpoint.exists():
            record = read(checkpoint)
            if record['raw_sha256'] != digest(raw):
                raise ValueError(f'原始 OCR 页被修改：{number}')
            if not local(root, page['text']).exists():
                local(root, page['text']).write_bytes(raw.read_bytes())
            continue
        if models is None:
            models = create_model_dict()
        converter = PdfConverter(config={'page_range': [number - 1], 'force_ocr': True,
                                         'use_llm': False}, artifact_dict=models)
        rendered = converter(str(root / 'input/book.pdf'))
        raw.parent.mkdir(parents=True, exist_ok=True)
        save_output(rendered, str(raw.parent), raw.stem)
        if not raw.exists():
            raise ValueError(f'Marker 未输出页 {number} 的 Markdown')
        write(checkpoint, {'page': number, 'raw_sha256': digest(raw), 'engine': engine})
        text = local(root, page['text'])
        # Never replace agent corrections during resume.
        if not text.exists():
            text.write_bytes(raw.read_bytes())
        print(f'OCR {number}/{len(book["pages"])}', flush=True)


if __name__ == '__main__':
    main()
