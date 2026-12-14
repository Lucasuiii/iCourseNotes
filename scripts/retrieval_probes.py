"""Small hand-authored contrast set. Keep separate from the frozen real-course scores."""


def fixture():
    documents = [
        ('Riemann integral', '对有界函数作区间分割，若网格趋于零时任意取样的和趋向同一个值，则称它 Riemann 可积。'),
        ('Lebesgue integral', '从下方用非负简单函数逐次逼近，按取值集合的测度求和。'),
        ('Cauchy criterion', '序列收敛当且仅当充分靠后的任意两项之差可以任意小。'),
        ('期望与方差', r'二阶矩存在时有 $\operatorname{Var}(X)=E[X^2]-E[X]^2$。'),
        ('中心极限定理', '独立同分布且方差有限时，标准化样本和依分布趋近标准正态分布。'),
        ('强大数定律', '独立同分布且绝对一阶矩存在时，样本均值几乎必然收敛到总体期望。'),
        ('分部积分', r'乘积求导导出 $\int u\,dv=uv-\int v\,du$。'),
        ('一致可积', '随机变量族的尾部绝对期望能够统一控制到任意小。'),
    ]
    probes = [
        ('typo','Rimaan积分',0), ('typo','Lebesge 积分',1), ('typo','Caucy 判别法',2),
        ('translation','黎曼积分',0), ('translation','勒贝格积分',1), ('translation','柯西准则',2),
        ('paraphrase','用越来越窄的小矩形估算曲线下的面积',0),
        ('paraphrase','大量重复试验后平均值为什么稳定下来',5),
        ('paraphrase','许多独立误差叠加后为什么呈钟形',4),
        ('formula', r'Var(X)=E[X^2]-E[X]^2',3), ('formula',r'\int u\,dv',6),
        ('cross-course','uniform integrability in measure theory',7),
        ('negative','低秩矩阵的奇异值分解',None), ('negative','如何求解热传导方程',None),
    ]
    lectures = [dict(id=f'd{i}',sub_id=str(i),course_id=str(i in (3,4,5,7)),
                     course_title='概率论' if i in (3,4,5,7) else '数学分析', title=title,
                     date='2026-12-01',term='fall',term_label='秋',summary=f'## {title}\n\n{text}')
                for i,(title,text) in enumerate(documents)]
    questions = [dict(id=str(n), category=category, split='holdout', query=query,
                      expected_targets=[] if i is None else [dict(lecture_id=f'd{i}',
                        evidence_substrings=[documents[i][1][:8]])])
                 for n,(category,query,i) in enumerate(probes)]
    return dict(lectures=lectures, questions=questions)
