# Eval results — one-screen summary

```
file                                              pass_rate    pass@1   mem_hit   reframe     avg_s   total_s      base   adapter  pass_mean  pass@1mean
--------------------------------------------------------------------------------------------------------------------------------------------------------
data/eval/30b_substrate.json                           1.0       0.8       0.0       0.0   125.046    625.23                                        
data/eval/abl_full.json                                1.0       0.6                 0.2     5.737     28.69                                        
data/eval/abl_no_decay.json                            0.8       0.8                 0.2     6.614     33.08                                        
data/eval/abl_no_negatives.json                        0.8       0.4                 0.2     8.674     43.38                                        
data/eval/abl_no_proof.json                            0.8       0.6                 0.2     7.329     36.65                                        
data/eval/abl_no_speckeys.json                         0.8       0.6                 0.4     8.685     43.43                                        
data/eval/abl_seeded_full.json                                                                                                         0.8       0.6
data/eval/abl_seeded_no_decay.json                                                                                                    0.75       0.5
data/eval/abl_seeded_no_negatives.json                                                                                                 0.8       0.6
data/eval/abl_seeded_no_proof.json                                                                                                     0.9       0.8
data/eval/abl_seeded_no_speckeys.json                                                                                                  0.8       0.6
data/eval/base_rebuild.json                            1.0       0.6       0.0       0.4    50.727    253.64                                        
data/eval/base_v2.json                                 1.0       0.6       0.0       0.2    20.462    102.31                                        
data/eval/base_v3.json                                 1.0       0.6       0.2       0.2    12.425     62.13                                        
data/eval/base_v4.json                                 1.0       0.6       0.2       0.6     16.33     81.65                                        
data/eval/base_v5.json                                 1.0       0.6       0.2       0.2    30.293    151.47                                        
data/eval/base_v6.json                                 1.0       0.8       0.0       0.2    13.216     66.08                                        
data/eval/base_v7.json                                 1.0       0.4       0.0       0.4     22.81    114.05                                        
data/eval/baseline.json                                0.8       0.6       0.2       0.2    13.385     66.93                                        
data/eval/codegen_cold.json                            0.6       0.6       0.0       0.4    13.222     66.12                                        
data/eval/codegen_escalated.json                       0.8       0.6       0.6       0.2    59.933    299.67                                        
data/eval/codegen_warm.json                            0.6       0.6       0.4       0.4     13.37     66.86                                        
data/eval/codegen_warm2.json                           0.8       0.4       0.4       0.2     9.813     49.08                                        
data/eval/codegen_warm3.json                           0.8       0.8       0.8       0.2    10.171     50.86                                        
data/eval/cold.json                                    0.8       0.4       0.0       0.4    13.125     65.63                                        
data/eval/final_escalated.json                         1.0       0.4       0.0       0.2    21.435    107.18                                        
data/eval/final_v2.json                                1.0       0.6       0.0       0.2     6.927     34.64                                        
data/eval/lora_ab_fair.json                                                                                      0.778     0.889                    
data/eval/lora_ab_inproc.json                                                                                    0.667     0.889                    
data/eval/newhw/30b_cold.json                          1.0       0.8       0.0       0.0     8.617     43.09                                        
data/eval/newhw/base_cold.json                         1.0       0.4       0.0       0.4    12.128     60.65                                        
data/eval/newhw/base_warm.json                         1.0       1.0       1.0       0.0     2.793     13.97                                        
data/eval/newhw/colibri_canon_base30.json              1.0       0.6       0.0       0.0    86.865    434.33                                        
data/eval/newhw/colibri_canon_colibri_clean.json       0.8       0.8       0.6       0.4    50.364    252.45                                        
data/eval/newhw/colibri_scale_cold.json              0.889     0.667       0.0     0.222    53.602    482.43                                        
data/eval/newhw/colibri_scale_warm_router.json         1.0     0.889     0.889       0.0     3.909     36.75                                        
data/eval/newhw/ctx_32768.json                         0.6       0.6       0.4       0.4    12.511     62.56                                        
data/eval/newhw/ctx_4096.json                          0.8       0.6       0.4       0.4     9.293     46.47                                        
data/eval/newhw/mru_30b_baseline.json                  0.0       0.0                         87.44                                                  
data/eval/newhw/mru_30b_fewshot.json                 0.333       0.0                        79.673                                                  
data/eval/newhw/mru_7b_baseline.json                   0.0       0.0                        51.198                                                  
data/eval/newhw/mru_7b_fewshot.json                  0.333       0.0                        33.128                                                  
data/eval/newhw/mru_senior_baseline.json               1.0       0.0                        77.139                                                  
data/eval/newhw/mru_senior_fewshot.json              0.333       0.0                        95.846                                                  
data/eval/newhw/scale_cold.json                      0.778     0.667     0.222     0.222     7.976      71.8                                        
data/eval/newhw/scale_warm_router.json                 1.0     0.778     0.778     0.222     4.891      45.7                                        
data/eval/newhw/senior_base_cold.json                  0.8       0.8       0.6       0.2    39.131    195.66                                        
data/eval/newhw/senior_esc_cold.json                   0.8       0.4       0.2       0.4    29.573    147.87                                        
data/eval/newhw/senior_scale_cold.json                 1.0     0.778     0.444       0.0    50.704    456.35                                        
data/eval/newhw/senior_transfer.json                   0.8       0.6       0.4       0.2    44.558    228.58                                        
data/eval/newhw/spec_scale_cold.json                 0.889     0.889     0.444     0.111    52.955    476.61                                        
data/eval/newhw/spec_scale_warm_router.json          0.889     0.889     0.889     0.111    52.174     469.6                                        
data/eval/newhw/specialist_contract.json               0.6       0.6       0.0       0.4     65.37    326.85                                        
data/eval/newhw/specialist_esc.json                    0.8       0.6       0.4       0.2    81.865    409.33                                        
data/eval/newhw/specialist_json.json                   0.8       0.6       0.2       0.2    65.228    326.14                                        
data/eval/newhw/specialist_json2.json                  1.0       1.0       0.6       0.0    56.951    284.76                                        
data/eval/newhw/specialist_moe.json                    0.8       0.6       0.0       0.2    62.455    312.28                                        
data/eval/newhw/specialist_v4.json                     0.8       0.8       0.6       0.2    24.239     121.2                                        
data/eval/newhw/theme_generalist.json                  0.8       0.6       0.4       0.2    17.092     85.46                                        
data/eval/newhw/theme_numeric2_ab.json                                                                           0.667       1.0                    
data/eval/newhw/theme_routed.json                      1.0       1.0       0.6       0.0    12.695     78.54                                        
data/eval/newhw/transfer_r1.json                       0.8       0.8       0.8       0.2    13.206     72.13                                        
data/eval/newhw/transfer_r2.json                       0.8       0.8       0.8       0.2    13.256     72.45                                        
data/eval/newhw/transfer_r3.json                       0.8       0.8       0.8       0.2    12.995     71.12                                        
data/eval/newhw/transfer_warm_first.json               0.8       0.4       0.2       0.4     9.582     48.55                                        
data/eval/scale_cold.json                            0.889     0.778     0.222     0.222     6.921     62.31                                        
data/eval/scale_warm_router.json                       1.0     0.889     0.889       0.0     3.909     36.75                                        
data/eval/server_cold.json                             0.8       0.4       0.0       0.4    16.772     83.87                                        
data/eval/server_escalated.json                        1.0       1.0       0.0       0.4    12.553     62.77                                        
data/eval/server_warm.json                             0.8       0.6       0.4       0.4    15.786     78.94                                        
data/eval/server_warm_7b.json                          0.8       0.4       0.2       0.2    22.236    111.19                                        
data/eval/transfer_cold.json                           0.6       0.2       0.0       0.4    28.322    141.62                                        
data/eval/transfer_grow.json                           0.6       0.6       0.4       0.4    13.095     65.48                                        
data/eval/transfer_r7b.json                            0.8       0.8       0.8       0.2    12.338      62.7                                        
data/eval/transfer_router.json                         0.8       0.8       0.4       0.2    155.17    790.76                                        
data/eval/transfer_spec.json                           0.8       0.8       0.8       0.2    16.003     80.88                                        
data/eval/transfer_speckeys.json                       0.8       0.8       0.6       0.2     11.26     56.31                                        
data/eval/transfer_speckeys2.json                      1.0       1.0       1.0       0.0     3.982     19.92                                        
data/eval/transfer_warm.json                           0.6       0.4       0.2       0.4    11.483     57.42                                        
data/eval/transfer_warm_canon.json                     0.6       0.6       0.2       0.4    12.284     61.43                                        
data/eval/transfer_warm_v3.json                        0.6       0.6       0.6       0.4    13.736     68.69                                        
data/eval/transfer_warm_v4.json                        0.4       0.4       0.4       0.6    14.243     71.22                                        
data/eval/verified_cold.json                           0.8       0.4       0.0       0.4    14.662     73.31                                        
data/eval/warm.json                                    0.8       0.6       0.4       0.2    10.781     53.91                                        
```
