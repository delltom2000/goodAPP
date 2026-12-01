# Xread Vietnamese models

- Vietnamese speech recognition uses the multilingual Whisper small model from [OpenAI Whisper](https://github.com/openai/whisper), MIT. The local GGML weights come from [whisper.cpp](https://huggingface.co/ggerganov/whisper.cpp/blob/5359861c739e955e79d9a303bcbc70fb988958b1/ggml-small-q5_1.bin).
- Vietnamese-to-Chinese translation uses [Meta AI M2M100 418M](https://huggingface.co/facebook/m2m100_418M), MIT. The local INT8 weights and tokenizer come from [Auralmira's CTranslate2 conversion](https://huggingface.co/auralmira/m2m100-418M-ct2-int8/tree/e205afefce2fd6933a1dca3b92b5063894f2f2bb).
