terraform {
  required_version = ">= 1.6.0"
  required_providers {
    kubernetes = {
      source  = "hashicorp/kubernetes"
      version = "~> 2.33"
    }
    helm = {
      source  = "hashicorp/helm"
      version = "~> 2.16"
    }
  }
}

variable "namespace" {
  type    = string
  default = "meridian"
}

variable "gateway_replicas" {
  type    = number
  default = 2
}

resource "kubernetes_namespace_v1" "meridian" {
  metadata {
    name = var.namespace
  }
}

resource "helm_release" "meridian" {
  name       = "meridian"
  chart      = "${path.module}/../helm/meridian"
  namespace  = kubernetes_namespace_v1.meridian.metadata[0].name
  depends_on = [kubernetes_namespace_v1.meridian]

  set {
    name  = "replicaCount.gateway"
    value = var.gateway_replicas
  }
}
