#!/usr/bin/env python3
# -*- coding: utf-8 -*-
'''apprentissage_signaux_multiple Apprentissage d'un réseau LSTM.

-------------------------------------------------------------------------------
Prédiction de la pollution de l'air (particules fines < 2.5nm)
Programme pour réaliser l'apprentissage d'un réseau LSTM dont les données sont
multidimensionnelles (signaux temporels multiple).

Le fichier de données pollution.csv contient les signaux suivants:

  date: année-mois-jour heure (ne sera pas utilisé dans cet exemple)
  pollution: particules fines < 2.5 nm (en ug/cm3)
  dew: point de rosée (en Celsius)
  temp: température (en Celsius)
  press: pression atmosphérique (en hecto Pascal)
  wd: direction du vent (N: nord, S: sud, E: est, W: ouest)
  ws: vitesse cumulée du vent (km/h)
  snow: heure cumulée de neige (en heure)
  rain: heure cumulée de pluie (en heure)

Note: Il y a 24 mesures par jour (1 mesure / heure).

La prédiction est sur la pollution en fonction des autres signaux. Une fenêtre
de +3 pas de temps pour l'entrée, 0 pas de temps pour la sortie. Donc, on veut
prédire la valeur de la pollution en utilisant 3 valeurs antérieures des signaux.
-------------------------------------------------------------------------------

Convention PEP 8 (Python Enhencement Proposal 8):
  Variables -> snake_case
  Class -> PascalCase
  Constante -> SNAKE_CASE

'''

# Pour éliminer le message d'avertissement:
# "Your CPU supports instructions that this TensorFlow binary was not compiled to use: AVX AVX2"
import os
os.environ['TF_CPP_MIN_LOG_LEVEL'] = '2'

# Utiliser la fonction de conversion des signaux
from conversion_signaux import signaux_apprentissage_supervise as ss
from math import sqrt
from numpy import mean, concatenate
from matplotlib import pyplot
from pandas import read_csv
from pandas import DataFrame
from pandas import concat
from sklearn.preprocessing import MinMaxScaler
from sklearn.preprocessing import LabelEncoder
from sklearn.metrics import mean_absolute_error
import tensorflow as tf
from tensorflow.python.keras.models import Sequential
from tensorflow.python.keras.layers import Dense
from tensorflow.python.keras.layers import LSTMV1
from tensorflow.python.keras.callbacks import EarlyStopping, ModelCheckpoint
#from sklearn.model_selection import KFold
from sklearn.model_selection import TimeSeriesSplit
# Pour mesurer la durée d'exécution de ce programme
import time
import numpy as np


#datafile = "pollution.csv"
datafile = "capteurDataCsv.csv"
#datafile = "feeds.csv"


PERIODE_ECHANTILLONNAGE = 20.0   # secondes entre deux mesures
PERIODE_MODULATION = 1800.0      # période de la sinusoïde lente (30min), en secondes
PROFONDEUR_MODULATION = 0.2      # amplitude relative de la modulation (0.2 = ±20 %)
NB_ECHANTILLONS_AFFICHES = 720   # sous-ensemble affiché (720 x 20 s = 4 h)


#   y(t) = x(t) * (1 + m * sin(2 * pi * f * t))
# sinusoide lente echantillonné par les valeurs normé (entre 0 et 1)
# def moduler_signaux(vals, indices) -> tuple[np.ndarray, np.ndarray]:
#   t = indices * PERIODE_ECHANTILLONNAGE            # temps en secondes
#   f = 1.0 / PERIODE_MODULATION                     # fréquence en Hz (~0.000278 Hz)
#   enveloppe = 1.0 + PROFONDEUR_MODULATION * np.sin(2 * np.pi * f * t)
#   return vals * enveloppe[:, np.newaxis], t

def moduler_signaux(vals, indices) -> tuple[np.ndarray, np.ndarray]:
  t = indices * PERIODE_ECHANTILLONNAGE            # temps en secondes
  f = 1.0 / PERIODE_MODULATION                     # fréquence en Hz (~0.000278 Hz)
  enveloppe = 0.5 *(1.0 + np.sin(2 * np.pi * f * t))
  return vals * enveloppe[:, np.newaxis], t


def afficher_modulation(t, avant, apres, noms) -> None:
  n = min(NB_ECHANTILLONS_AFFICHES, len(t))
  nb_signaux = avant.shape[1]
  fig, axes = pyplot.subplots(nb_signaux, 1, sharex=True,
                              figsize=(10, 2.5 * nb_signaux), squeeze=False)
  for i in range(nb_signaux):
    ax = axes[i, 0]
    ax.plot(t[:n] / 60, avant[:n, i], label='avant modulation')
    ax.plot(t[:n] / 60, apres[:n, i], label='après modulation')
    ax.set_ylabel(str(noms[i]))
    ax.grid(True, alpha=0.3)
    ax.legend(loc='upper right')
  axes[-1, 0].set_xlabel('Temps (minutes)')
  fig.suptitle(f'Modulation sinusoïdale (période {PERIODE_MODULATION / 60:.0f} min, '
               f'profondeur {PROFONDEUR_MODULATION * 100:.0f} %)')
  fig.tight_layout()
  pyplot.show()
# --------------------------------------------------------------------
# pretraitement_donnees
# --------------------------------------------------------------------
# Cette fonction effectue:
# - La lecture du fichier de données
# - La conversion des données catégorielles en données numériques
# - La gestion des valeurs manquantes
# - La détection et la gestion des valeurs abberrantes (outliers)
# - La normalisation des données entre [0, 1] 
# Sorties:
# - vals_normalisees : données normalisées (ndarray)
# - scaler : objet de normalisation (MinMaxScaler)
# --------------------------------------------------------------------
def pretraitement_donnees() -> tuple[np.ndarray, MinMaxScaler]: 
  # << Charger le fichier de données >>
  # Lire le fichier CVS et produire un dataframe pandas à la sortie
  data = read_csv(datafile, header = 0, index_col = 0, encoding = 'ISO-8859-1')
  # Prendre les données sous forme d'un tableau numpy
  vals = data.values

  # --------------------------------------------------------------------
  # Note: rendu ici, le tableau vals contient les données suivantes:
  # colonne :  0        1        2      3     4    5     6     7
  #           pollution dew      temp   press wd   ws    snow  rains
  # --------------------------------------------------------------------

  # << Convertir les données catégorielles en données numériques >>
  # Il faut encoder la colonne 'wd' qui contient des catégories (format text)
  # On utilise un encodeur de scikit-learn
  encoder = LabelEncoder()
  # La 5e colonne est la colonne 'wd' alors on transforme les valeurs de la
  # colonne 4 en nombres entiers
  ##vals[:,4] = encoder.fit_transform(vals[:,4])

  # << Forcer toutes les données en type float à 64 bits >>
  vals = vals.astype('float64')

  # << Détecter les valeurs manquantes et les remplacer par une valeur numérique >>
  # On appelle cela l'imputation des données manquantes.
  for i in range(vals.shape[1]):
    # Par exemple, remplacer les valeurs manquantes par la moyenne de la colonne
    col = vals[:, i]
    col[np.isnan(col)] = np.nanmean(col)

  # << Détecter les valeurs abberrantes (outliers) >>
  # Marquer les lignes contenant au moins un outlier (méthode IQR) puis les supprimer.
  # Appliquer sur des données susceptibles d'avoir des outliers.
  # Par exemple, pollution, dew, temp, press, ws
  
  rows_to_drop = np.zeros(vals.shape[0], dtype=bool)
  for i in (0, 1, 2): #, 3, 5
    col = vals[:, i]
    Q1 = np.percentile(col, 25)
    Q3 = np.percentile(col, 75)
    IQR = Q3 - Q1
    lower_bound = Q1 - 1.5 * IQR
    upper_bound = Q3 + 1.5 * IQR
    rows_to_drop |= (col < lower_bound) | (col > upper_bound)

  indices = np.arange(vals.shape[0])   # numéro d'échantillon d'origine
  if rows_to_drop.any():
    vals = vals[~rows_to_drop, :]
    indices = indices[~rows_to_drop]


  # << Normalisation des données >>   
  # On effectuera la normalisation des donneées entre [0, 1] car les données
  # ne suivent pas une distribution normale. On utilise une fonction de
  # normalisation de scikit-learn.
  scaler = MinMaxScaler(feature_range = (0, 1))
  vals_normalisees = scaler.fit_transform(vals)
  # On ne normalise pas la colonne 'wd' (colonne 4) car elle contient
  # une variable catégorielle encodée.
  #vals_normalisees[:, 4] = vals[:,4]
  
  # Modulation par une sinusoïde lente 
  vals_avant = vals_normalisees.copy()
  vals_normalisees, t = moduler_signaux(vals_normalisees, indices) #vals
  afficher_modulation(t, vals_avant, vals_normalisees, data.columns[:vals_normalisees.shape[1]])
  

  return vals_normalisees, scaler

# --------------------------------------------------------------------
# conversion_format
# --------------------------------------------------------------------
# Cette fonction convertit les données en format de décalage pour
# l'apprentissage supervisé.
# Entrée:
# - donnees : données normalisées (ndarray)
# Sortie:
# - vals_converties : données converties (dataframe pandas)
# --------------------------------------------------------------------
def conversion_format(donnees) -> DataFrame:
  # -------------------------------------------------------------------------
  # On est prêt pour la conversion des données en format convenable pour
  # l'apprentissage supervisé. 
  # Pour cet exemple, on décale l'entrée de 3 et la sortie de 0. Le datafrane
  # contient aura alors "(décalage x nb. signaux) + nb. signaux" colonnes.
  # Autrement dit, on aura (3 x 8) + 8 = 32 colonnes. 
  # -------------------------------------------------------------------------
  print('Décalage en entrée = 3, décalage à la sortie = 1 - 1 = 0')
  vals_converties = ss(donnees, 3, 2)
  #print(f'Shape après conversion: {vals_converties.shape}')

  # --------------------------------------------------------------------
  # Note: rendu ici, le datafrane vals_converties contient les colonnes
  #
  #   var1(t-3)...var8(t-3) var1(t-2)...var8(t-2) var1(t-1)...var8(t-1)
  #   var1(t)...var8(t)
  #
  # où var1 = pollution, var2 = dew, var3 = temp, var4 = press, 
  #    var5 = wd, var6 = ws, var7 = rain, var8 = snow
  # --------------------------------------------------------------------

  # -------------------------------------------------------------------------
  # On veut effectuer la prédiction sur la pollution en utilisant 3 pas de
  # temps antérieurs des signaux et 0 pas de temps de la cible (pollution)
  # On doit alors enlever les colonnes qui sont inutiles. Ici, les colonnes
  # de sortie var2(t) à var8(t) ne sont pas nécessaires. Ces colonnes à 
  # la sortie inutiles sont les colonnes 25 à 32.
  # -------------------------------------------------------------------------
  vals_converties.drop(vals_converties.columns[[9, 10, 12, 13]], axis = 1, inplace = True)
  #print(f'Shape après drop: {vals_converties.shape}')
  return vals_converties


def calculer_mae_denormalisee(Y_val, Y_predit, scaler) -> tuple[float, float]:
  # Dénormaliser Y_val et Y_predit pour le calcul de la MAE
  # Note: cette étape n'est nécessaire que car on veut afficher la MAE
  #       dans les mêmes unités que les données d'origine.

  # a refaire pour Leq (+ cest les deux dernieres valeurs)
  n_cibles = 2

  # Aplatir (n, 1, 2) -> (n, 2)
  Y_val = np.asarray(Y_val).reshape(-1, n_cibles)
  Y_predit = np.asarray(Y_predit).reshape(-1, n_cibles)

  Y_val_full = np.zeros((Y_val.shape[0], scaler.n_features_in_))
  Y_predit_full = np.zeros((Y_predit.shape[0], scaler.n_features_in_))
  Y_val_full[:, -n_cibles:] = Y_val
  Y_predit_full[:, -n_cibles:] = Y_predit

  Y_val_inv = scaler.inverse_transform(Y_val_full)[:, -n_cibles:]
  Y_predit_inv = scaler.inverse_transform(Y_predit_full)[:, -n_cibles:]

  mae = mean_absolute_error(Y_val_inv, Y_predit_inv)

  return mae, np.mean(Y_val_inv)


def main():
  # -----------------------------------------------------------------------------
  # 0) Lire et prétraiter les données
  # -----------------------------------------------------------------------------
  print("0) Lire les données du ficher '.csv' et prétraiter les données...")
  donnees_normalisees, scaler = pretraitement_donnees()

  np.random.seed(42)
  tf.random.set_seed(42)

  # -----------------------------------------------------------------------------
  # 1) Convertir les données normalisées en format de décalage
  # -----------------------------------------------------------------------------
  print("1) Convertir les données en format de décalage...")
  donnees_converties = conversion_format(donnees_normalisees)
  # Montrer quelques valeurs des signaux convertis
  '''
  print('Colonnes: 0 à 7')
  print(donnees_converties.iloc[0:5,0:8])
  # Ensuite montrer les 8 colonnes de sortie
  print('Colonnes: 8 à 15')
  print(donnees_converties.iloc[0:5,8:16])
  print('Colonnes: 16 à 23')
  print(donnees_converties.iloc[0:5,16:24])
  print('Sortie (pollution):')
  print(donnees_converties.iloc[0:5,24])
  '''
  #donnees_converties.to_csv('donnees_converties.csv', index = False)

  # --------------------------------------------------------------------
  # 3) Définir le réseau LSTM
  # --------------------------------------------------------------------
  print('Définir les hyperparamètres du modèle prédictif...')
  nb_cellules = 50 #10      # Nombre de cellule: à ajuster pour de meilleurs résultats
  nb_sorties = 2
  print(f'LSTM à 3 couches, {nb_cellules} cellules par couche et {nb_sorties} sortie')

  # --------------------------------------------------------------------
  # 4) Définir les paramètres d'entraînement
  # --------------------------------------------------------------------
  print("Définir les paramètres d'entraînement...")
  bsize = 32  #64        # Taille des lots: à ajuster pour de meilleurs résultats
  nepochs = 50 #35         # Nombre d'époches: à ajuster pour de meilleurs résultats
  fonction_perte = 'mae'
  print(f'Entraînement: taille des lots = {bsize}, epoches = {nepochs},', end='')
  print(f' Fonction de perte: {fonction_perte}')

  # -------------------------------------------------------------------------
  # 5) Entraîner et valider le réseau par la méthode du holdout.
  #    4 années pour l'entrainement et 1 année pour la validation.
  # -------------------------------------------------------------------------
  print(f"Validation finale par holdout")
  print("Partition des données")
  # Pour chaque ensemble, séparer en X (entrée) et Y (sortie)
  nb_lignes, nb_cols = donnees_converties.shape

  #entrainement_X = X[:(365 * 4 * 24), :, :]
  #validation_X = X[(365 * 4 * 24):, :, :]
  # entrainement_Y = Y[:(365 * 4 * 24),]
  # validation_Y = Y[(365 * 4 * 24):,]

  apprentissage = donnees_converties.values[:int(round(nb_lignes) * 0.7), :]
  validation = donnees_converties.values[int(round(nb_lignes) * 0.7):, :]
  apprentissage_X, apprentissage_Y = apprentissage[:, :-2], apprentissage[:, -2:]
  validation_X, validation_Y = validation[:, :-2], validation[:, -2:]

  apprentissage_X = apprentissage_X.reshape((apprentissage_X.shape[0], 1,
  apprentissage_X.shape[1]))
  validation_X = validation_X.reshape((validation_X.shape[0], 1,
  validation_X.shape[1]))

  # -------------------------------------------------------------------------
  # Keras exige des tenseurs 3D en entrée pour l'apprentissage alors il
  # faut reformater les tableaux selon le shape suivant:
  #   (Taille de l'échantillon, pas de temps, nombre de valeurs dans le pas)
  # ------------------------------------------------------------------------- 
  print('Redimensionner les tenseurs selon le shape suivant:')
  print("(Taille de l'échantillon, pas de temps, nombre de valeurs dans le pas)")
  print(F"Le shape du tenseur d'entrainement X: {apprentissage_X.shape}")
  print(F"Le shape du tenseur d'entrainement Y: {apprentissage_Y.shape}")
  print(F"Le shape du tenseur de validation X: {validation_X.shape}")
  print(F"Le shape du tenseur de validation Y: {validation_Y.shape}")

  # --------------------------------------------------------------------
  # 6) Définir et compiler le réseau
  # --------------------------------------------------------------------
  # Entraînement final pour affichage de l'historique
  # --------------------------------------------------------------------
  print('Construire le modèle prédictif... ', end='', flush=True)
  reseau = Sequential()
  reseau.add(LSTMV1(nb_cellules, return_sequences = True,
                  input_shape=(apprentissage_X.shape[1], apprentissage_X.shape[2])))
  reseau.add(LSTMV1(nb_cellules, return_sequences = True))
  reseau.add(LSTMV1(nb_cellules))
  reseau.add(Dense(nb_sorties))
  reseau.compile(loss=fonction_perte, optimizer='adam')

  fonction_es = EarlyStopping(monitor='val_loss', mode = 'min', verbose=1,patience = 50)

  fonction_mc = ModelCheckpoint(f'reseau_batch{bsize}_{1}LSTM{nb_cellules}.hdf5', 
                                monitor = 'val_loss', mode = 'min', verbose = 1, save_best_only = True)

  print('Entraîner le modèle prédictif... ', flush=True)
  history = reseau.fit(apprentissage_X, apprentissage_Y, epochs=nepochs, batch_size=bsize,
                        validation_data = (validation_X, validation_Y),
                        verbose=True, shuffle=False, callbacks=[fonction_es, fonction_mc])

  # --------------------------------------------------------------------
  # 7) Valider la performance du réseau
  # --------------------------------------------------------------------
  # Utiliser le jeu de validation pour la prédiction
  # --------------------------------------------------------------------  
  print("Valider le réseau...", flush=True)
  Y_predit = reseau.predict(validation_X, verbose = 0)
  #Y_predit = np.squeeze(Y_predit, axis=1)

  # Dénormaliser la colonne pollutionn pour le calcul de la MAE
  # Note: cette étape n'est nécessaire que si on veut afficher la MAE
  #       dans les mêmes unités que les données d'origine.
  mae, y_moyen = calculer_mae_denormalisee(validation_Y, Y_predit, scaler)
  print(f"MAE globale: {mae:.3f} ", end='')
  print(f"({(mae / y_moyen) * 100:.2f}% de la valeur moyenne validation_Y à {y_moyen:.3f})")
  return history, scaler

# *****************************************************************************
# Fonction principale
# *****************************************************************************
if __name__ == "__main__":
  # -----------------------------------------------------------------------------
  # Démarrer la mesure de la durée d'exécution
  # -----------------------------------------------------------------------------
  start = time.perf_counter()
  hist, scaler = main()
  #donnees_normalisees, scaler = pretraitement_donnees()
  # -----------------------------------------------------------------------------
  # Calculer et afficher la durée d'exécution
  # -----------------------------------------------------------------------------
  elapsed = time.perf_counter() - start
  print(F"<Durée d'exécution : {elapsed:.1f} secondes>")

  # -----------------------------------------------------------------------------
  # Afficher l'historique de l'entrainement
  # -----------------------------------------------------------------------------
  pyplot.plot(hist.history['loss'], label='entrainement')
  pyplot.plot(hist.history['val_loss'], label='validation')
  pyplot.legend(), pyplot.title("Courbe d'apprentissage du dernier bloc (MAE)")
  pyplot.xlabel('Epoch'), pyplot.ylabel('MAE')
  print('Fermer la fenêtre du graphique pour terminer...')
  pyplot.show()
