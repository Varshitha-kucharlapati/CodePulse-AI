import numpy as np
from sklearn.decomposition import PCA
from sklearn.preprocessing import StandardScaler


class Fusion:
    def __init__(self, device, seed, width):
        import torch

        self.torch = torch
        self.device = device
        self.seed = seed
        self.width = width
        self.embedding_scale = StandardScaler()
        self.pca = PCA(n_components=0.95, svd_solver="full")
        self.projected_scale = StandardScaler()

    def projection(self, embedding):
        return self.pca.transform(self.embedding_scale.transform(embedding))[:, :16]

    def combined(self, structured, embedding):
        return np.column_stack(
            (structured, self.projected_scale.transform(self.projection(embedding)))
        )

    def fit(self, structured, embedding, targets):
        torch = self.torch
        self.embedding_scale.fit(embedding)
        self.pca.fit(self.embedding_scale.transform(embedding))
        self.projected_scale.fit(self.projection(embedding))
        x = torch.as_tensor(
            self.combined(structured, embedding), dtype=torch.float32, device=self.device
        )
        y = torch.as_tensor(targets, dtype=torch.float32, device=self.device)
        torch.manual_seed(self.seed)
        self.head = torch.nn.Sequential(
            torch.nn.Linear(x.shape[1], self.width), torch.nn.GELU(), torch.nn.Linear(self.width, 1)
        ).to(self.device)
        optimizer = torch.optim.AdamW(self.head.parameters(), lr=0.01, weight_decay=0.02)
        weight = torch.tensor(
            (len(targets) - int(sum(targets))) / int(sum(targets)), device=self.device
        )
        loss = torch.nn.BCEWithLogitsLoss(pos_weight=weight)
        self.head.train()
        for _ in range(60):
            optimizer.zero_grad()
            value = loss(self.head(x).squeeze(1), y)
            value.backward()
            optimizer.step()
        self.head.eval()
        return self

    def predict(self, structured, embedding):
        x = self.torch.as_tensor(
            self.combined(structured, embedding), dtype=self.torch.float32, device=self.device
        )
        with self.torch.inference_mode():
            return self.torch.sigmoid(self.head(x).squeeze(1)).cpu().numpy()
