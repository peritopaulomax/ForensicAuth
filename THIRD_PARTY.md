# Componentes de terceiros

O ForensicAuth é distribuído sob **AGPL-3.0** (arquivo `LICENSE`).
`vendor/` e `models/` **não** passam a ser AGPL: cada um conserva a licença original.
Esta lista descreve o que está no diretório local. Ausência de arquivo de licença
não autoriza uso além do que o autor publicar na origem.

Levantamento feito no clone local em 22/12/2026. Não é parecer jurídico.

## Dependência com efeito sobre a licença do conjunto

| Projeto | Autor | Licença | Link | Restrição |
|---|---|---|---|---|
| PyMuPDF (`fitz`) | Artifex Software | AGPL-3.0 ou licença comercial | https://pymupdf.readthedocs.io/ | Uso no conjunto exige AGPL-3.0, salvo licença comercial da Artifex |

## Código em `vendor/`

| Projeto | Autor | Licença | Link | Restrição |
|---|---|---|---|---|
| BR-Gen-main | autores do repositório local | CC BY 4.0 | arquivo `vendor/BR-Gen-main/LICENSE` | Atribuição |
| DINOv3-IML | The DINOv3-IML Authors | MIT | arquivo `vendor/DINOv3-IML/LICENSE` | Manter aviso de copyright |
| SAFE | autores do repositório local | Apache-2.0 | https://github.com/Ouxiang-Li/SAFE | NOTICE e patente conforme Apache-2.0 |
| bfree | GRIP-UNINA, University Federico II of Naples | licença própria (`LICENSE.txt`) | https://github.com/grip-unina/B-Free | Ler o texto local; não presumir uso comercial |
| deepfakebench | Chinese University of Hong Kong, Shenzhen | CC BY-NC 4.0, conforme o arquivo local | https://github.com/SCLBD/DeepfakeBench | Uso não comercial |
| df_arena_1b | Speech Arena 2025 e trechos MIT de terceiros | não comercial para contribuições próprias; trechos MIT | https://huggingface.co/Speech-Arena-2025/DF_Arena_1B_V_1 | Uso comercial das contribuições próprias exige licença comercial |
| dinov3 | Meta | DINOv3 License | arquivo `vendor/dinov3/LICENSE.md` | Termos próprios, distintos de MIT/Apache |
| dmimage_detection | GRIP-UNINA | Apache-2.0 | https://github.com/grip-unina/DMimageDetection | Apache-2.0 |
| grip_clipbased_synthetic | GRIP-UNINA | Apache-2.0 | https://github.com/grip-unina/ClipBased-SyntheticImageDetection | Apache-2.0 |
| sidbench | autores do repositório local | Apache-2.0 | arquivo `vendor/sidbench/LICENSE` | Apache-2.0 |
| tfcl | JunXue-tech | MIT | arquivo `vendor/tfcl/LICENSE` | Manter aviso de copyright |
| wedefense | autores do repositório local | Apache-2.0 | https://github.com/zlin0/wedefense | Apache-2.0 |
| sls_asvspoof (fairseq embutido) | fairseq authors | MIT no `fairseq-*/LICENSE` | arquivo local citado | O restante de `sls_asvspoof` não tem LICENSE na raiz |
| CAT-Net-main | não identificado no diretório | arquivo de licença não encontrado | https://github.com/mjkwon2021/CAT-Net | Não redistribuir sem conferir a origem |
| Co-Transformers-main | não identificado no diretório | arquivo de licença não encontrado | origem não registrada no README | Não redistribuir sem conferir a origem |
| MIML | não identificado no diretório | arquivo de licença não encontrado | origem não registrada no README | Não redistribuir sem conferir a origem |
| Mesorch | não identificado no diretório | arquivo de licença não encontrado | origem não registrada no README | Não redistribuir sem conferir a origem |
| MoE-FFD | não identificado no diretório | arquivo de licença não encontrado | origem não registrada no README | Não redistribuir sem conferir a origem |
| SAFIRE-main | não identificado no diretório | arquivo de licença não encontrado | origem não registrada no README | Não redistribuir sem conferir a origem |
| bitmind-subnet | não identificado no diretório | arquivo de licença não encontrado | origem não registrada no README | Não redistribuir sem conferir a origem |
| fake-video-detection | não identificado no diretório | arquivo de licença não encontrado | origem não registrada no README | Não redistribuir sem conferir a origem |
| grip-unina-trufor | não identificado no diretório | arquivo de licença não encontrado | https://github.com/grip-unina/TruFor | Não redistribuir sem conferir a origem |
| truebees_deepfake_detectors | não identificado no diretório | arquivo de licença não encontrado | origem não registrada no README | Não redistribuir sem conferir a origem |
| truvil | não identificado no diretório | arquivo de licença não encontrado | origem não registrada no README | Não redistribuir sem conferir a origem |
| videofact-wacv-2024 | não identificado no diretório | arquivo de licença não encontrado | origem não registrada no README | Não redistribuir sem conferir a origem |
| vilocal | não identificado no diretório | arquivo de licença não encontrado | origem não registrada no README | Não redistribuir sem conferir a origem |

## Pesos em `models/`

Nenhuma pasta de `models/` contém arquivo de licença na raiz local.
Os pesos conservam a licença publicada pela fonte. O ForensicAuth não os relicencia.

| Pasta | Técnica / origem | Licença no diretório local | Link | Restrição |
|---|---|---|---|---|
| `imdlbenco/` | TruFor, CAT-Net, MIML e correlatos | não encontrada | ver tabela de `vendor/` e README | Seguir a fonte de cada peso |
| `bfree/` | B-Free | não encontrada | https://github.com/grip-unina/B-Free | Seguir a licença do projeto |
| `grip_clipd/` | CLIP-D | não encontrada | https://github.com/grip-unina/ClipBased-SyntheticImageDetection | Seguir a fonte |
| `icpbrasil/` | âncoras ICP-Brasil | não encontrada | ITI | Uso institucional das cadeias publicadas |
| `lowres_fake_video/` | vídeo de baixa resolução | não encontrada | origem não registrada aqui | Não redistribuir sem conferir |
| `moe_ffd/` | MoE-FFD | não encontrada | origem não registrada aqui | Não redistribuir sem conferir |
| `pad/` | apresentação | não encontrada | origem não registrada aqui | Não redistribuir sem conferir |
| `prnu/` | PRNU | não encontrada | implementação local / origem do método | Não redistribuir pesos de terceiros sem conferir |
| `safire/` | SAFIRE | não encontrada | origem não registrada aqui | Não redistribuir sem conferir |
| `sepael/` | sepael | não encontrada | origem não registrada aqui | Não redistribuir sem conferir |
| `sls_spoofing/` | SLS | não encontrada | origem não registrada aqui | Não redistribuir sem conferir |
| `stil/` | STIL | não encontrada | origem não registrada aqui | Não redistribuir sem conferir |
| `synthetic_image_detection/` | ensemble SID | não encontrada | model cards citados no README | Seguir cada model card |
| `truebees_clip_d/` | TrueBees CLIP-D | não encontrada | origem não registrada aqui | Não redistribuir sem conferir |
| `truvil/` | TruVIL | não encontrada | origem não registrada aqui | Não redistribuir sem conferir |
| `videofact/` | VideoFACT | não encontrada | origem não registrada aqui | Não redistribuir sem conferir |
| `vilocal/` | ViLocal | não encontrada | origem não registrada aqui | Não redistribuir sem conferir |
| `wedefense_asv2025/` | WeDefense ASVspoof 2025 | não encontrada | https://huggingface.co/JYP2024/Wedefense_ASV2025_WavLM_Base_Pruning | Seguir o model card |

## O que esta lista não faz

- Não publica o repositório.
- Não altera licenças de `vendor/` nem de `models/`.
- Não substitui a leitura do arquivo de licença de cada projeto.
