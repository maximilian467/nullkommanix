"""Vorschläge für die Zuordnung von Konten der DATEV-Standardkontenrahmen SKR03 und SKR04.

Die Tabellen decken die üblichen Kontenbereiche ab. Ein Ziel ist die Endung eines
Positionsnamens der Taxonomie. Schreibweise: `Soll | Haben` unterscheidet nach dem Vorzeichen
des Saldos, `a, b` sind Alternativen (es gilt die erste, die es für die Rechtsform gibt).
Ziele mit @ haben eine Sonderbehandlung: @ust (alle Umsatzsteuerkonten gemeinsam) und
@kapital:Bewegung:Kapitalart (Privat- und Kapitalkonten).

Es bleiben Vorschläge: Individuell bebuchte Konten kann das Programm nicht erkennen.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from functools import lru_cache

from .berechnung import PRIVAT, form_von, zuordenbar
from .modell import BEWEGUNGEN, KAPITALKONTO, Konto, betrag_text
from .taxonomie import Taxonomie

SKR03 = """
0010-0034 intan.concessionBrands
0035-0037 intan.goodwill
0038-0039 intan.advPaym
0050-0059 landBuildings.landWithoutBuildings
0060-0064 landBuildings.rightEquivalentToLandWithoutBuildings
0065-0078 landBuildings.landWithoutBuildings
0079-0079 tan.inConstrAdvPaym
0080-0089 buildingsOnOwnLand.land
0090-0119 buildingsOnOwnLand.buildings
0120-0139 tan.inConstrAdvPaym
0140-0149 buildingsOnOwnLand.buildings
0150-0159 tan.inConstrAdvPaym
0160-0179 landBuildings.buildingsOnNonOwnedLand
0180-0189 tan.inConstrAdvPaym
0190-0194 landBuildings.buildingsOnNonOwnedLand
0195-0199 tan.inConstrAdvPaym
0200-0289 tan.machinery
0290-0299 tan.inConstrAdvPaym
0300-0319 otherEquipm.other
0320-0349 otherEquipm.passengerCars
0350-0379 otherEquipm.comVehicle
0380-0399 otherEquipm.otherTransportMeans
0400-0409 otherEquipm.factory
0410-0439 otherEquipm.office
0440-0449 otherEquipm.factory
0450-0479 otherEquipm.otherbga
0480-0484 otherEquipm.gwg
0485-0489 otherEquipm.gwgsammelposten
0490-0497 otherEquipm.otherbga
0498-0499 tan.inConstrAdvPaym
0570-0570 fin.otherFinAss.coopShares
0600-0629 liab.securities
0630-0699 liab.bank.other
0730-0749 liab.shareholders.gmbh, liab.other.shareholders
0800-0818 equity.subscribed.corp
0819-0819 equity.subscribed.ownSharesdeducted
0820-0829 equity.subscribed.unpaidCap
0840-0845 equity.capRes
0846-0849 revenueRes.legal
0851-0854 revenueRes.statutory
0855-0859 revenueRes.other
0860-0869 equity.retainedEarnings
0870-0879 @kapital:anfang:FK
0880-0889 @kapital:anfang:VK
0890-0899 liab.shareholders.gmbh, liab.other.shareholders
0900-0909 @kapital:anfang:KK
0910-0919 @kapital:anfang:VVK
0950-0954 pensions.direct
0955-0955 accruals.tax.other
0956-0957 accruals.tax.gewst
0961-0961 accruals.other
0962-0962 accruals.tax.other
0963-0963 accruals.tax.kst
0964-0967 accruals.other
0970-0975 accruals.other
0977-0977 accruals.other
0979-0979 accruals.other
0980-0982 bs.ass.prepaidExp
0984-0989 bs.ass.prepaidExp
0990-0991 bs.eqLiab.defIncome
0992-0999 receiv.trade.other
1000-1099 cashEquiv.cash
1100-1299 cashEquiv.bank | liab.bank.other
1330-1339 cashEquiv.cheques
1340-1349 securities.other
1360-1379 receiv.other.other | liab.other.other
1400-1449 receiv.trade.other
1450-1459 receiv.trade.shareholders
1460-1469 receiv.trade.other
1500-1506 receiv.other.other | liab.other.other
1507-1509 receiv.shareholders.gmbh, receiv.other.shareholders
1510-1519 inventory.advPaymPaid
1520-1529 receiv.other.other
1530-1539 receiv.other.employees
1540-1544 receiv.other.tradeTaxOverpayment
1545-1547 receiv.other.vat
1548-1548 receiv.other.vat
1549-1549 receiv.other.corpTaxOverpayment, receiv.other.otherTaxRec
1550-1569 receiv.other.other
1570-1589 @ust
1590-1599 receiv.other.other | liab.other.other
1600-1649 receiv.other.other | liab.trade.genOther
1650-1659 liab.trade.shareholders
1660-1699 liab.notes
1700-1709 liab.other.other
1710-1729 liab.advPaym
1730-1730 liab.other.other
1731-1735 liab.other.other
1736-1739 liab.other.theroffTax
1740-1740 liab.other.employees
1741-1741 liab.other.theroffTax
1742-1745 liab.other.thereoffSocSec
1746-1747 liab.other.theroffTax
1748-1748 liab.other.other
1749-1749 liab.other.theroffTax
1750-1753 liab.other.employees
1754-1754 liab.other.theroffTax
1755-1756 receiv.other.other | liab.other.other
1759-1759 liab.other.thereoffSocSec
1760-1789 @ust
1790-1791 receiv.other.vat | liab.other.theroffTax
1792-1799 receiv.other.other | liab.other.other
1800-1889 @kapital:entnahme:VK
1890-1899 @kapital:einlage:VK
1900-1989 @kapital:entnahme:VK
1990-1999 @kapital:einlage:VK
2020-2029 otherCost.otherOrdinary
2100-2102 regularInterest.other
2103-2104 regularInterest.relatedPayments
2107-2109 regularInterest.AO233a
2110-2113 regularInterest.other
2114-2114 regularInterest.PartnersLoans.other, regularInterest.other
2115-2116 regularInterest.other
2117-2117 regularInterest.PartnersLoans.participationOver25pt, regularInterest.other
2118-2122 regularInterest.other
2123-2124 expenses.amortDiscount
2125-2125 regularInterest.other
2126-2126 regularInterest.EStG4_4aFixedAssets, regularInterest.other
2127-2127 expenses.annuities
2128-2128 regularInterest.partners, regularInterest.other
2129-2129 regularInterest.other
2130-2139 expenses.discount
2140-2149 netInterest.expenses.other
2150-2169 otherCost.currLoss
2170-2179 otherCost.otherOrdinary
2200-2207 netIncome.tax.kst
2208-2212 netIncome.tax.soli
2213-2215 netIncome.tax.kest
2216-2219 netIncome.tax.soli
2280-2280 tax.prevPeriodPaid
2281-2281 tax.prevPeriodPaid | tax.prevPeriodReceived
2282-2282 tax.prevPeriodReceived
2283-2284 tax.releaseTaxProv
2285-2286 netIncome.otherTaxes, otherTaxes.other
2287-2288 netIncome.otherTaxes, otherTaxes.other
2289-2289 netIncome.otherTaxes, otherTaxes.other
2300-2309 otherCost.otherOrdinary
2310-2310 otherCost.disposFixAss.bookValue.tan
2311-2311 otherCost.disposFixAss.bookValue.intan
2312-2314 otherCost.disposFixAss.bookValue.fin
2315-2315 otherOpRevenue.disposFixAss.bookValue.tan
2316-2316 otherOpRevenue.disposFixAss.bookValue.intan
2317-2318 otherOpRevenue.disposFixAss.bookValue.fin
2325-2325 otherCost.disposCurrAss
2350-2374 otherCost.fixingLandBuildings
2375-2379 netIncome.otherTaxes, otherTaxes.GrSt
2380-2389 otherCost.otherOrdinary
2400-2409 otherCost.regAllowance
2430-2449 currAss.receiv.other
2450-2450 transferValuatonPresentYear.global
2451-2451 transferValuatonPresentYear.specific
2520-2529 otherOpRevenue.miscellaneous
2650-2656 deposits.banks
2657-2659 deposits.AO233a
2660-2669 otherOpRevenue.currGains
2670-2689 income.other
2700-2709 otherOpRevenue.miscellaneous
2710-2714 otherOpRevenue.revalFixAss
2715-2719 otherOpRevenue.revalCurrAss
2725-2726 otherOpRevenue.disposCurrAss
2730-2730 releaseLossProv.globalValuation
2731-2731 releaseLossProv.specificValuation
2732-2734 otherOpRevenue.recoveryWriteoffs
2735-2735 otherOpRevenue.releaseProv
2736-2739 otherOpRevenue.releasLiab
2742-2742 otherOpRevenue.insuranceRefunds
2743-2748 otherOpRevenue.subsidies
2749-2749 otherOpRevenue.miscellaneous
2750-2759 otherOpRevenue.miscellaneous
2860-2869 equity.retainedEarnings
2870-2870 equity.retainedEarnings
3000-3009 rawMatConsSup.unknownVAT
3010-3019 rawMatConsSup.reducedRateVAT
3020-3029 rawMatConsSup.unknownVAT
3030-3039 rawMatConsSup.generalRateVAT
3040-3059 rawMatConsSup.unknownVAT
3060-3069 rawMatConsSup.intraEU
3070-3090 rawMatConsSup.unknownVAT
3091-3091 rawMatConsSup.reducedRateVAT
3092-3092 rawMatConsSup.generalRateVAT
3093-3099 rawMatConsSup.unknownVAT
3100-3105 services.unknownVAT
3106-3108 services.OtherDedInputTax
3109-3109 services.OtherNonDedInputTax
3110-3144 services.UStG13bDedInputTax
3145-3149 services.UStG13bNonDedInputTax
3200-3299 purchased.unknownVAT
3300-3349 purchased.reducedRateVAT
3400-3419 purchased.generalRateVAT
3420-3439 purchased.intraEU
3440-3499 purchased.generalRateVAT
3500-3549 purchased.unknownVAT
3550-3558 purchased.intraEU
3559-3599 purchased.unknownVAT
3600-3699 purchased.withoutVAT
3700-3700 purchased.unknownVAT
3701-3701 rawMatConsSup.unknownVAT
3702-3709 purchased.unknownVAT
3710-3713 purchased.reducedRateVAT
3714-3714 rawMatConsSup.reducedRateVAT
3715-3715 rawMatConsSup.generalRateVAT
3716-3716 purchased.unknownVAT
3717-3718 rawMatConsSup.intraEU
3719-3719 purchased.unknownVAT
3720-3723 purchased.generalRateVAT
3724-3729 purchased.intraEU
3730-3730 purchased.unknownVAT
3731-3732 purchased.reducedRateVAT
3733-3733 rawMatConsSup.unknownVAT
3734-3734 rawMatConsSup.reducedRateVAT
3735-3737 purchased.generalRateVAT
3738-3738 rawMatConsSup.generalRateVAT
3739-3740 purchased.generalRateVAT
3741-3744 rawMatConsSup.intraEU
3745-3749 purchased.intraEU
3750-3751 purchased.reducedRateVAT
3752-3752 purchased.unknownVAT
3753-3753 rawMatConsSup.unknownVAT
3754-3754 rawMatConsSup.reducedRateVAT
3755-3755 rawMatConsSup.generalRateVAT
3756-3759 purchased.unknownVAT
3760-3761 purchased.generalRateVAT
3762-3779 purchased.unknownVAT
3780-3781 purchased.reducedRateVAT
3782-3782 purchased.unknownVAT
3783-3783 rawMatConsSup.unknownVAT
3784-3784 rawMatConsSup.reducedRateVAT
3785-3785 rawMatConsSup.generalRateVAT
3786-3789 purchased.unknownVAT
3790-3791 purchased.generalRateVAT
3792-3792 rawMatConsSup.unknownVAT
3793-3899 purchased.unknownVAT
3950-3954 purchased.inventoryChange
3955-3959 rawMatConsSup.inventoryChange
3960-3969 purchased.inventoryChange
3970-3979 inventory.material
3980-3989 inventory.finishedAndMerch
4100-4123 staff.salaries.misc
4124-4124 staff.salaries.managerPartner, staff.salaries.misc
4125-4129 staff.salaries.misc
4130-4138 socExp.other
4139-4139 staff.salaries.misc
4140-4144 staff.salaries.voluntayBenefits
4145-4151 staff.salaries.voluntayBenefits
4152-4154 staff.salaries.inKind
4155-4159 staff.salaries.misc
4160-4169 social.pensions.other
4170-4189 staff.salaries.misc
4190-4194 staff.salaries.misc
4195-4199 staff.salaries.minijobs
4200-4209 leaseFix.other
4210-4214 leaseFix.other
4215-4218 leasingAll.immovable
4219-4219 leaseFix.partners, leaseFix.other
4220-4229 leaseFix.other
4230-4249 otherCost.energyCost
4250-4259 otherCost.otherOrdinary
4260-4269 otherCost.fixingLandBuildings
4270-4299 otherCost.otherOrdinary
4300-4309 otherCost.otherOrdinary
4320-4339 netIncome.tax.gewst
4340-4359 netIncome.otherTaxes, otherTaxes.other
4360-4369 otherCost.insurance
4370-4379 social.pensions.other
4380-4395 otherCost.insurance
4396-4398 otherCost.otherOrdinary
4500-4509 otherCost.vehicles
4510-4519 netIncome.otherTaxes, otherTaxes.other
4520-4569 otherCost.vehicles
4570-4579 leasingAll.moveable
4580-4599 otherCost.vehicles
4600-4629 otherCost.marketing
4630-4634 gifts.deductible
4635-4637 gifts.nondeductible
4638-4639 gifts.deductible
4640-4649 otherCost.marketing
4650-4650 entertainment.deductible
4651-4652 limitedDeductible.other
4653-4653 otherCost.marketing
4654-4654 entertainment.nonDeductible
4655-4659 limitedDeductible.other
4660-4669 otherCost.employee
4670-4699 otherCost.businessTravelOwner, otherCost.employee
4700-4759 otherCost.freight
4760-4779 otherCost.fees
4780-4799 otherCost.otherOrdinary
4800-4809 otherCost.fixing
4810-4819 leasingAll.moveable
4822-4823 fixAss.otherIntan
4824-4825 fixAss.goodwill
4826-4826 except.otherIntan
4827-4829 except.goodwill
4830-4830 deprAmort.fixAss.tan.other
4831-4831 tan.buildings
4832-4832 deprAmort.fixAss.tan.other
4833-4839 tan.buildings
4840-4849 except.tan
4850-4852 specific.impairment
4853-4854 otherCost.deductValueEStG7g_2
4855-4859 tan.lowValueAs
4860-4861 tan.lowValueAs
4862-4869 tan.lowValueAsCollItem
4870-4874 financialsExcept.other
4875-4879 amortFinanc.secCurrAss
4880-4885 currAss.receiv.other
4886-4889 currAss.inventory
4900-4908 otherCost.miscellaneous
4909-4909 services.unknownVAT
4910-4929 otherCost.communication
4930-4944 otherCost.otherOrdinary
4945-4945 otherCost.training
4946-4947 otherCost.staffRelated
4948-4948 otherCost.otherRemunerationPartners, otherCost.otherOrdinary
4949-4949 otherCost.liabilityRemunerationPartners, otherCost.otherOrdinary
4950-4959 otherCost.legalConsulting
4960-4963 leaseMoveable.other
4964-4964 otherCost.concessLicenses
4965-4968 leasingAll.moveable
4969-4999 otherCost.otherOrdinary
7000-7099 inventory.inProgress
7100-7149 inventory.finishedAndMerch
8100-8119 taxExemptUStG4_8.other
8120-8124 grossSales.taxExemptUStG4_1a
8125-8129 grossSales.taxExemptUStG4_1b
8140-8149 grossSales.taxExemptUStG4_2til7
8150-8189 grossSales.taxExemptOther
8195-8199 grossSales.taxExemptUStG19_1
8200-8299 grossSales.unknownVAT
8300-8314 grossSales.reducedRateVAT
8315-8319 grossSales.generalRateVAT
8320-8329 grossSales.untaxable
8330-8334 grossSales.otherRateVAT
8335-8335 grossSales.UStG13b
8336-8336 grossSales.untaxable
8337-8337 grossSales.UStG13b
8338-8339 grossSales.untaxable
8340-8349 grossSales.otherRateVAT
8400-8449 grossSales.generalRateVAT
8500-8589 grossSales.unknownVAT
8590-8599 nonCashBenefitsOther
8600-8609 otherOpRevenue.miscellaneous
8610-8610 nonCashBenefitsOther
8611-8619 nonCashBenefitsCompCar
8700-8709 reductionsFromGrossSales.unknownVAT
8710-8719 reductionsFromGrossSales.reducedRateVAT
8720-8729 reductionsFromGrossSales.generalRateVAT
8730-8730 reductionsFromGrossSales.unknownVAT
8731-8735 reductionsFromGrossSales.reducedRateVAT
8736-8739 reductionsFromGrossSales.generalRateVAT
8740-8749 reductionsFromGrossSales.unknownVAT
8750-8759 reductionsFromGrossSales.reducedRateVAT
8760-8769 reductionsFromGrossSales.generalRateVAT
8770-8779 reductionsFromGrossSales.unknownVAT
8780-8789 reductionsFromGrossSales.reducedRateVAT
8790-8799 reductionsFromGrossSales.generalRateVAT
8800-8816 otherCost.disposFixAss.sale.tan
8817-8817 otherCost.disposFixAss.sale.intan
8818-8819 otherCost.disposFixAss.sale.fin
8820-8836 otherOpRevenue.disposFixAss.sale.tan
8837-8837 otherOpRevenue.disposFixAss.sale.intan
8838-8839 otherOpRevenue.disposFixAss.sale.fin
8900-8919 ownConsumption.merchandiseWithdrawals, otherOpRevenue.miscellaneous
8920-8920 ownConsumption.otherWithdrawals
8921-8921 ownConsumption.privateUseVehicles, ownConsumption.otherWithdrawals
8922-8923 ownConsumption.otherWithdrawals
8924-8924 ownConsumption.privateUseVehicles, ownConsumption.otherWithdrawals
8925-8949 ownConsumption.otherWithdrawals
8960-8989 totalOutput.inventoryChange
8990-8999 totalOutput.ownWork
"""

SKR04 = """
0100-0142 intan.concessionBrands
0150-0169 intan.goodwill
0170-0199 intan.advPaym
0200-0209 landBuildings.landWithoutBuildings
0210-0214 landBuildings.rightEquivalentToLandWithoutBuildings
0215-0229 landBuildings.landWithoutBuildings
0230-0239 buildingsOnOwnLand.land
0240-0329 buildingsOnOwnLand.buildings
0330-0399 landBuildings.buildingsOnNonOwnedLand
0400-0499 tan.machinery
0500-0519 otherEquipm.other
0520-0539 otherEquipm.passengerCars
0540-0559 otherEquipm.comVehicle
0560-0619 otherEquipm.otherTransportMeans
0620-0634 otherEquipm.factory
0635-0659 otherEquipm.office
0660-0669 otherEquipm.otherbga
0670-0674 otherEquipm.gwg
0675-0679 otherEquipm.gwgsammelposten
0680-0699 otherEquipm.otherbga
0700-0799 tan.inConstrAdvPaym
0980-0980 fin.otherFinAss.coopShares
1000-1039 inventory.material
1040-1099 inventory.inProgress
1100-1179 inventory.finishedAndMerch
1180-1189 inventory.advPaymPaid
1190-1199 inventory.advPaymReceived
1200-1249 receiv.trade.other
1250-1259 receiv.trade.shareholders
1300-1306 receiv.other.other | liab.other.other
1307-1309 receiv.shareholders.gmbh, receiv.other.shareholders
1340-1349 receiv.other.employees
1350-1368 receiv.other.other
1369-1369 receiv.other.socInsur
1370-1399 receiv.other.other | liab.other.other
1400-1419 @ust
1420-1432 receiv.other.vat
1433-1434 receiv.other.vat
1435-1439 receiv.other.tradeTaxOverpayment
1450-1455 receiv.other.corpTaxOverpayment, receiv.other.otherTaxRec
1456-1499 receiv.other.other | liab.other.other
1510-1549 securities.other
1550-1599 cashEquiv.cheques
1600-1699 cashEquiv.cash
1700-1899 cashEquiv.bank | liab.bank.other
1900-1949 bs.ass.prepaidExp
2000-2009 @kapital:anfang:FK
2010-2019 @kapital:anfang:VK
2020-2029 liab.shareholders.gmbh, liab.other.shareholders
2030-2049 @kapital:anfang:VK
2050-2059 @kapital:anfang:KK
2060-2069 @kapital:anfang:VVK
2070-2099 liab.shareholders.gmbh, liab.other.shareholders
2100-2179 @kapital:entnahme:VK
2180-2199 @kapital:einlage:VK
2200-2499 @kapital:entnahme:VK
2500-2579 @kapital:entnahme:VK
2580-2599 @kapital:einlage:VK
2600-2899 @kapital:entnahme:VK
2900-2908 equity.subscribed.corp
2909-2909 equity.subscribed.ownSharesdeducted
2910-2919 equity.subscribed.unpaidCap
2920-2929 equity.capRes
2930-2939 revenueRes.legal
2950-2959 revenueRes.statutory
2960-2969 revenueRes.other
2970-2979 equity.retainedEarnings
3000-3019 pensions.direct
3020-3029 accruals.tax.other
3030-3039 accruals.tax.gewst
3040-3049 accruals.tax.kst
3050-3059 accruals.tax.other
3070-3091 accruals.other
3093-3097 accruals.other
3099-3099 accruals.other
3100-3149 liab.securities
3150-3249 liab.bank.other
3250-3299 liab.advPaym
3300-3339 receiv.other.other | liab.trade.genOther
3340-3349 liab.trade.shareholders
3350-3399 liab.notes
3500-3509 liab.other.other
3510-3519 liab.shareholders.gmbh, liab.other.shareholders
3520-3529 liab.other.silentPartner
3540-3549 liab.other.profitPartLoans
3550-3639 liab.other.other
3640-3659 liab.shareholders.gmbh, liab.other.shareholders
3700-3719 liab.other.theroffTax
3720-3725 liab.other.employees
3726-3726 liab.other.theroffTax
3727-3729 liab.other.employees
3730-3739 liab.other.theroffTax
3740-3759 liab.other.thereoffSocSec
3760-3769 liab.other.theroffTax
3770-3789 liab.other.employees
3790-3799 receiv.other.other | liab.other.other
3800-3840 @ust
3841-3849 receiv.other.vat | liab.other.theroffTax
3850-3899 @ust
3900-3949 bs.eqLiab.defIncome
4000-4099 grossSales.unknownVAT
4100-4119 taxExemptUStG4_8.other
4120-4124 grossSales.taxExemptUStG4_1a
4125-4129 grossSales.taxExemptUStG4_1b
4140-4149 grossSales.taxExemptUStG4_2til7
4150-4184 grossSales.taxExemptOther
4185-4199 grossSales.taxExemptUStG19_1
4200-4299 grossSales.unknownVAT
4300-4314 grossSales.reducedRateVAT
4315-4319 grossSales.generalRateVAT
4320-4329 grossSales.untaxable
4330-4334 grossSales.otherRateVAT
4335-4335 grossSales.UStG13b
4336-4336 grossSales.untaxable
4337-4337 grossSales.UStG13b
4338-4339 grossSales.untaxable
4340-4349 grossSales.otherRateVAT
4400-4449 grossSales.generalRateVAT
4500-4599 grossSales.unknownVAT
4600-4638 ownConsumption.merchandiseWithdrawals, otherOpRevenue.miscellaneous
4639-4639 ownConsumption.privateUseVehicles, ownConsumption.otherWithdrawals
4640-4644 ownConsumption.otherWithdrawals
4645-4645 ownConsumption.privateUseVehicles, ownConsumption.otherWithdrawals
4646-4689 ownConsumption.otherWithdrawals
4700-4709 reductionsFromGrossSales.unknownVAT
4710-4719 reductionsFromGrossSales.reducedRateVAT
4720-4729 reductionsFromGrossSales.generalRateVAT
4730-4730 reductionsFromGrossSales.unknownVAT
4731-4735 reductionsFromGrossSales.reducedRateVAT
4736-4739 reductionsFromGrossSales.generalRateVAT
4740-4749 reductionsFromGrossSales.unknownVAT
4750-4759 reductionsFromGrossSales.reducedRateVAT
4760-4769 reductionsFromGrossSales.generalRateVAT
4770-4779 reductionsFromGrossSales.unknownVAT
4780-4789 reductionsFromGrossSales.reducedRateVAT
4790-4799 reductionsFromGrossSales.generalRateVAT
4800-4819 totalOutput.inventoryChange
4820-4829 totalOutput.ownWork
4830-4839 otherOpRevenue.miscellaneous
4840-4843 otherOpRevenue.currGains
4844-4849 otherOpRevenue.disposFixAss.sale.tan
4850-4850 otherOpRevenue.disposFixAss.sale.intan
4851-4854 otherOpRevenue.disposFixAss.sale.fin
4855-4855 otherOpRevenue.disposFixAss.bookValue.tan
4856-4856 otherOpRevenue.disposFixAss.bookValue.intan
4857-4858 otherOpRevenue.disposFixAss.bookValue.fin
4860-4869 otherOpRevenue.miscellaneous
4905-4909 otherOpRevenue.disposCurrAss
4910-4914 otherOpRevenue.revalFixAss
4915-4919 otherOpRevenue.revalCurrAss
4920-4922 releaseLossProv.globalValuation
4923-4924 releaseLossProv.specificValuation
4925-4929 otherOpRevenue.recoveryWriteoffs
4930-4932 otherOpRevenue.releaseProv
4933-4934 otherOpRevenue.releasLiab
4940-4946 nonCashBenefitsOther
4947-4947 nonCashBenefitsCompCar
4948-4949 nonCashBenefitsOther
4960-4969 otherOpRevenue.miscellaneous
4970-4971 otherOpRevenue.insuranceRefunds
4972-4974 otherOpRevenue.miscellaneous
4975-4999 otherOpRevenue.subsidies
5000-5109 rawMatConsSup.unknownVAT
5110-5119 rawMatConsSup.reducedRateVAT
5120-5129 rawMatConsSup.unknownVAT
5130-5139 rawMatConsSup.generalRateVAT
5140-5159 rawMatConsSup.unknownVAT
5160-5169 rawMatConsSup.intraEU
5170-5190 rawMatConsSup.unknownVAT
5191-5191 rawMatConsSup.reducedRateVAT
5192-5192 rawMatConsSup.generalRateVAT
5193-5199 rawMatConsSup.unknownVAT
5200-5299 purchased.unknownVAT
5300-5349 purchased.reducedRateVAT
5400-5419 purchased.generalRateVAT
5420-5439 purchased.intraEU
5440-5499 purchased.generalRateVAT
5500-5549 purchased.unknownVAT
5550-5558 purchased.intraEU
5559-5599 purchased.unknownVAT
5600-5699 purchased.withoutVAT
5700-5700 purchased.unknownVAT
5701-5701 rawMatConsSup.unknownVAT
5702-5709 purchased.unknownVAT
5710-5713 purchased.reducedRateVAT
5714-5714 rawMatConsSup.reducedRateVAT
5715-5715 rawMatConsSup.generalRateVAT
5716-5716 purchased.unknownVAT
5717-5718 rawMatConsSup.intraEU
5719-5719 purchased.unknownVAT
5720-5723 purchased.generalRateVAT
5724-5729 purchased.intraEU
5730-5730 purchased.unknownVAT
5731-5732 purchased.reducedRateVAT
5733-5733 rawMatConsSup.unknownVAT
5734-5734 rawMatConsSup.reducedRateVAT
5735-5737 purchased.generalRateVAT
5738-5738 rawMatConsSup.generalRateVAT
5739-5740 purchased.generalRateVAT
5741-5744 rawMatConsSup.intraEU
5745-5749 purchased.intraEU
5750-5751 purchased.reducedRateVAT
5752-5752 purchased.unknownVAT
5753-5753 rawMatConsSup.unknownVAT
5754-5754 rawMatConsSup.reducedRateVAT
5755-5755 rawMatConsSup.generalRateVAT
5756-5759 purchased.unknownVAT
5760-5761 purchased.generalRateVAT
5762-5779 purchased.unknownVAT
5780-5781 purchased.reducedRateVAT
5782-5782 purchased.unknownVAT
5783-5783 rawMatConsSup.unknownVAT
5784-5784 rawMatConsSup.reducedRateVAT
5785-5785 rawMatConsSup.generalRateVAT
5786-5789 purchased.unknownVAT
5790-5791 purchased.generalRateVAT
5792-5792 rawMatConsSup.unknownVAT
5793-5879 purchased.unknownVAT
5880-5884 purchased.inventoryChange
5885-5885 rawMatConsSup.inventoryChange
5886-5899 purchased.inventoryChange
5900-5905 services.unknownVAT
5906-5908 services.OtherDedInputTax
5909-5909 services.OtherNonDedInputTax
5910-5944 services.UStG13bDedInputTax
5945-5949 services.UStG13bNonDedInputTax
6000-6023 staff.salaries.misc
6024-6024 staff.salaries.managerPartner, staff.salaries.misc
6025-6034 staff.salaries.misc
6035-6036 staff.salaries.minijobs
6037-6059 staff.salaries.misc
6060-6071 staff.salaries.voluntayBenefits
6072-6074 staff.salaries.inKind
6075-6079 staff.salaries.misc
6080-6099 staff.salaries.misc
6100-6129 socExp.other
6130-6139 staff.salaries.voluntayBenefits
6140-6169 social.pensions.other
6170-6199 staff.social.other
6200-6204 fixAss.otherIntan
6205-6209 fixAss.goodwill
6210-6219 except.otherIntan
6220-6220 deprAmort.fixAss.tan.other
6221-6221 tan.buildings
6222-6222 deprAmort.fixAss.tan.other
6223-6229 tan.buildings
6230-6239 except.tan
6240-6242 specific.impairment
6243-6249 otherCost.deductValueEStG7g_2
6250-6259 deprAmort.fixAss.tan.other
6260-6263 tan.lowValueAs
6264-6269 tan.lowValueAsCollItem
6270-6271 currAss.receiv.other
6272-6279 currAss.inventory
6280-6299 currAss.receiv.other
6300-6302 otherCost.miscellaneous
6303-6303 services.unknownVAT
6304-6304 otherCost.miscellaneous
6305-6313 leaseFix.other
6314-6314 leaseFix.partners, leaseFix.other
6315-6315 leaseFix.other
6316-6316 leasingAll.immovable
6317-6318 leaseFix.other
6319-6319 leaseFix.partners, leaseFix.other
6320-6329 otherCost.energyCost
6330-6334 otherCost.otherOrdinary
6335-6339 otherCost.fixingLandBuildings
6340-6349 otherCost.otherOrdinary
6350-6359 otherCost.fixingLandBuildings
6390-6398 otherCost.otherOrdinary
6400-6435 otherCost.insurance
6436-6439 otherCost.otherOrdinary
6440-6449 staff.salaries.misc
6450-6459 otherCost.fixingLandBuildings
6460-6497 otherCost.fixing
6498-6499 leasingAll.moveable
6500-6559 otherCost.vehicles
6560-6569 leasingAll.moveable
6570-6599 otherCost.vehicles
6600-6609 otherCost.marketing
6610-6619 gifts.deductible
6620-6624 gifts.nondeductible
6625-6629 gifts.deductible
6630-6639 otherCost.marketing
6640-6640 entertainment.deductible
6641-6642 limitedDeductible.other
6643-6643 otherCost.marketing
6644-6644 entertainment.nonDeductible
6645-6649 limitedDeductible.other
6650-6669 otherCost.employee
6670-6699 otherCost.businessTravelOwner, otherCost.employee
6700-6769 otherCost.freight
6770-6779 otherCost.fees
6780-6799 otherCost.otherOrdinary
6800-6814 otherCost.communication
6815-6820 otherCost.otherOrdinary
6821-6821 otherCost.training
6822-6822 otherCost.staffRelated
6823-6823 otherCost.otherRemunerationPartners, otherCost.otherOrdinary
6824-6824 otherCost.liabilityRemunerationPartners, otherCost.otherOrdinary
6825-6834 otherCost.legalConsulting
6835-6836 leaseMoveable.other
6837-6839 otherCost.concessLicenses
6840-6844 leasingAll.moveable
6845-6879 otherCost.otherOrdinary
6880-6883 otherCost.currLoss
6884-6889 otherCost.disposFixAss.sale.tan
6890-6890 otherCost.disposFixAss.sale.intan
6891-6894 otherCost.disposFixAss.sale.fin
6895-6895 otherCost.disposFixAss.bookValue.tan
6896-6896 otherCost.disposFixAss.bookValue.intan
6897-6899 otherCost.disposFixAss.bookValue.fin
6905-6909 otherCost.disposCurrAss
6910-6919 otherCost.regAllowance
6920-6922 transferValuatonPresentYear.global
6923-6924 transferValuatonPresentYear.specific
6930-6959 otherCost.regAllowance
6960-6969 otherCost.otherOrdinary
7100-7104 deposits.banks
7105-7109 deposits.AO233a
7110-7129 income.other
7130-7139 income.discount
7200-7209 financialsExcept.other
7210-7219 amortFinanc.secCurrAss
7300-7302 regularInterest.other
7303-7304 regularInterest.relatedPayments
7305-7309 regularInterest.AO233a
7310-7313 regularInterest.other
7314-7314 regularInterest.PartnersLoans.other, regularInterest.other
7315-7316 regularInterest.other
7317-7317 regularInterest.PartnersLoans.participationOver25pt, regularInterest.other
7318-7322 regularInterest.other
7323-7324 expenses.amortDiscount
7325-7325 regularInterest.other
7326-7326 regularInterest.EStG4_4aFixedAssets, regularInterest.other
7327-7327 expenses.annuities
7328-7328 regularInterest.partners, regularInterest.other
7329-7339 regularInterest.other
7340-7349 expenses.discount
7350-7354 netInterest.expenses.other
7355-7359 expenses.loanFees
7600-7607 netIncome.tax.kst
7608-7609 netIncome.tax.soli
7610-7629 netIncome.tax.gewst
7630-7632 netIncome.tax.kest
7633-7639 netIncome.tax.soli
7640-7640 tax.prevPeriodPaid
7641-7641 tax.prevPeriodPaid | tax.prevPeriodReceived
7642-7642 tax.prevPeriodReceived
7643-7644 tax.releaseTaxProv
7650-7679 netIncome.otherTaxes, otherTaxes.other
7680-7684 netIncome.otherTaxes, otherTaxes.GrSt
7685-7689 netIncome.otherTaxes, otherTaxes.other
7690-7691 netIncome.otherTaxes, otherTaxes.other
7692-7693 netIncome.otherTaxes, otherTaxes.other
7694-7699 netIncome.otherTaxes, otherTaxes.other
7700-7729 equity.retainedEarnings
"""

RAHMEN = {"SKR03": SKR03, "SKR04": SKR04}

# Woran man den Kontenrahmen erkennt: Bezeichnung, übliche Nummern in SKR03 und in SKR04
_MERKMALE = (
    (r"\bbank\b|sparkasse|volksbank|girokonto", (1200, 1299), (1800, 1899)),
    (r"^(haupt)?kasse\b", (1000, 1099), (1600, 1699)),
    (r"erlöse", (8000, 8999), (4000, 4999)),
    (r"forderungen aus l", (1400, 1499), (1200, 1299)),
    (r"verbindlichkeiten aus l(ief|[ .+&u]|$)", (1600, 1699), (3300, 3399)),
    (r"vorsteuer\b", (1570, 1589), (1400, 1449)),
    (r"^umsatzsteuer", (1760, 1799), (3800, 3899)),
    (r"gezeichnetes kapital|stammkapital", (800, 809), (2900, 2909)),
    (r"wareneingang|wareneinkauf", (3000, 3999), (5000, 5999)),
    (r"gehälter|löhne", (4100, 4199), (6000, 6099)),
    (r"^miete|raumkosten", (4200, 4229), (6305, 6319)),
    (r"abschreibung", (4820, 4899), (6200, 6299)),
    (r"bürobedarf", (4930, 4939), (6815, 6819)),
    (r"werbekosten", (4600, 4629), (6600, 6609)),
    (r"^gewerbesteuer$", (4320, 4329), (7610, 7619)),
    (r"^körperschaftsteuer$", (2200, 2209), (7600, 7607)),
)

# Übliche Wörter der Buchhaltung, die in den amtlichen Bezeichnungen fehlen, je SKR04-Konto.
# Die Tabelle oben macht daraus die Position, passend zu Rechtsform und Taxonomie.
_STICHWORTE = """
0135 software programme edv lizenz domain website webseite
0150 firmenwert goodwill praxiswert kundenstamm
0520 pkw auto kfz kraftfahrzeug firmenwagen
0540 lkw lieferwagen transporter kraftfahrzeug nutzfahrzeug
0620 werkzeuge
0640 ladeneinrichtung einrichtung theke regale
0650 büroeinrichtung büromöbel möbel computer laptop hardware drucker server smartphone einrichtung
0670 gwg geringwertige wirtschaftsgüter
1140 warenlager warenbestand lagerbestand handelsware
1350 kaution mietkaution
1420 vorsteuer umsatzsteuer
1460 geldtransit paypal kreditkarten
1600 kasse bargeld zahlungsmittel
1800 bankkonto girokonto geschäftskonto kontokorrent volksbank sparkasse paypal tagesgeld zahlungsmittel
2970 gewinnvortrag verlustvortrag
3079 urlaubsrückstellung
3095 jahresabschluss abschlusskosten
3150 bankdarlehen bankkredit investitionsdarlehen kontokorrent volksbank sparkasse
3250 kundenanzahlung anzahlung
3500 verrechnungskonto kreditkarten
3510 gesellschafterdarlehen
3730 lohnsteuer kirchensteuer umsatzsteuer zahllast finanzamt
3740 sozialversicherung
4730 skonti rabatte erlösschmälerung
4830 übriger ertrag
4845 anlagenverkauf
4645 privatnutzung privatanteil firmenwagen
4947 sachbezug sachbezüge
4970 versicherungserstattung versicherungsentschädigung schadensersatz
5000 material materialeinkauf rohstoffe skonto skonti boni rabatte
5110 material
5130 material
5400 wareneingang wareneinkauf
5730 skonto skonti boni rabatte
5800 bezugsnebenkosten anschaffungsnebenkosten zoll
5900 fremdleistungen subunternehmer fremdarbeiten
5906 fremdleistungen subunternehmer fremdarbeiten
6020 gehalt gehälter
6110 krankenkasse sozialaufwendungen
6120 berufsgenossenschaft
6305 miete mietnebenkosten raumkosten
6310 miete mietaufwendungen raumkosten ladenlokal büromiete
6325 gas strom wasser heizung energie nebenkosten
6330 reinigung putzen
6400 versicherung haftpflicht
6420 beiträge kammer ihk verband gema rundfunkbeitrag
6436 säumniszuschlag säumniszuschläge verspätungszuschlag mahngebühren
6495 wartung edv it-kosten
6530 benzin tanken treibstoff kfz kraftfahrzeug autokosten fahrzeugkosten parkgebühren
6540 kfz-reparatur
6560 leasing leasingraten kfz-leasing
6600 werbung marketing anzeigen messe dekoration google aufmerksamkeiten
6645 bußgelder geldbuße strafe nicht abziehbar
6650 reisekosten hotel bahn verpflegung
6670 reisekosten hotel bahn verpflegung
6740 versand ausgangsfracht paket
6800 porto briefmarken versand
6805 telefon handy mobilfunk internet
6810 internet hosting cloud
6815 bürobedarf büromaterial
6820 fachliteratur zeitschriften bücher
6821 weiterbildung seminar schulung
6825 rechtsanwalt anwalt notar beratung
6827 steuerberater abschlusskosten jahresabschluss
6830 steuerberater buchführung lohnbuchhaltung
6837 lizenz software cloud abo saas
6845 werkzeug kleingeräte
6850 betriebsbedarf arbeitskleidung
6855 bankgebühren kontoführung kartengebühren geldverkehr paypal
6859 entsorgung müll abfall
6880 währungsdifferenzen kursverlust
6930 forderungsverluste forderungsausfälle
7685 kfz-steuern kraftfahrzeugsteuer
"""


@lru_cache(maxsize=None)
def _tabelle(rahmen: str) -> tuple[list[int], list[tuple[int, str]]]:
    beginne, ziele = [], []
    for zeile in RAHMEN[rahmen].strip().splitlines():
        bereich, ziel = zeile.split(" ", 1)
        von, bis = bereich.split("-")
        beginne.append(int(von))
        ziele.append((int(bis), ziel))
    return beginne, ziele


def _ziel(rahmen: str, nummer: str, laenge: int) -> str:
    """Eintrag der Tabelle; bei längeren Sachkonten zählen die ersten vier Stellen."""
    if not re.fullmatch(r"[0-9]+", nummer):
        return ""
    vier = int(nummer.zfill(laenge)[:4])
    beginne, ziele = _tabelle(rahmen)
    i = bisect_right(beginne, vier) - 1
    return ziele[i][1] if i >= 0 and vier <= ziele[i][0] else ""


def aufloesen(tax: Taxonomie, form: str, verfahren: str, endungen: str) -> str:
    """Erste Alternative, die für diese Rechtsform auf genau eine Position passt."""
    moeglich = zuordenbar(tax, form, verfahren)
    for endung in (e.strip() for e in endungen.split(",")):
        treffer = [n for n in moeglich if n == endung or n.endswith("." + endung)]
        if len(treffer) == 1:
            return treffer[0]
    return ""


def erkennen(konten: list[Konto], laenge: int = 4) -> str:
    """SKR03 oder SKR04, wenn Nummern und Bezeichnungen klar für einen sprechen, sonst leer."""
    stimmen = [0, 0]
    daneben, getroffen = set(), set()  # übliche Bezeichnung, aber nur Nummern, die zu keinem der Rahmen passen
    for k in konten:
        if not re.fullmatch(r"[0-9]+", k.nummer):
            continue
        vier = int(k.nummer.zfill(laenge)[:4])
        for muster, *bereiche in _MERKMALE:
            if re.search(muster, k.name.lower()):
                passt = [von <= vier <= bis for von, bis in bereiche]
                (getroffen if any(passt) else daneben).add(muster)
                stimmen = [s + p for s, p in zip(stimmen, passt)]
    a, b = stimmen
    if max(a, b) < 2 or max(a, b) < len(daneben - getroffen):
        return ""
    return "SKR03" if a > 3 * b else "SKR04" if b > 3 * a else ""


def bestimmen(gewuenscht: str, konten: list[Konto], laenge: int = 4) -> tuple[str, str]:
    """Kontenrahmen für die Vorschläge und ein Hinweis dazu. `gewuenscht` ist auch „auto“ oder leer."""
    erkannt = erkennen(konten, laenge)
    if gewuenscht == "auto":
        if erkannt:
            return erkannt, f"Kontenrahmen {erkannt} erkannt."
        return "", (
            "Der Kontenrahmen wurde nicht erkannt, deshalb ist nichts automatisch zugeordnet. Ist es SKR03 oder SKR04, "
            "bitte angeben und neu einlesen."
        )
    if gewuenscht in RAHMEN and erkannt and erkannt != gewuenscht:
        return gewuenscht, f"Achtung: Die Konten sehen nach {erkannt} aus, zugeordnet wurde aber nach {gewuenscht}."
    return (gewuenscht if gewuenscht in RAHMEN else ""), ""


def ohne_merkkonten(konten: list[Konto], rahmen: str) -> tuple[list[Konto], list[str]]:
    """Klasse 9 enthält in SKR03 und SKR04 nur statistische Konten, etwa für einen Investitionsabzugsbetrag."""
    merk = [k for k in konten if k.nummer.startswith("9")] if rahmen in ("SKR03", "SKR04") else []
    if not merk or sum(k.saldo for k in merk) or len(merk) == len(konten):
        return konten, []
    liste = "; ".join(f"{k.nummer} {k.name} {betrag_text(k.saldo)}" for k in merk)
    hinweis = (
        f"Merkkonten der Klasse 9 gehören nicht in Bilanz oder GuV, ergeben zusammen 0,00 € und wurden weggelassen: {liste}. "
        f"Die Summen der Unterlage sind deshalb je {betrag_text(sum(k.saldo for k in merk if k.saldo > 0))} € höher. Bitte "
        "prüfen, ob etwas davon zu den steuerlichen Korrekturen gehört, zum Beispiel ein Investitionsabzugsbetrag."
    )
    return [k for k in konten if k not in merk], [hinweis]


def suchworte(tax: Taxonomie, form: str, verfahren: str) -> dict[str, str]:
    """Position -> zusätzliche Wörter, unter denen man sie finden soll."""
    worte: dict[str, str] = {}
    for zeile in _STICHWORTE.strip().splitlines():
        nummer, text = zeile.split(" ", 1)
        for ziel in _ziel("SKR04", nummer, 4).split("|"):
            if position := aufloesen(tax, form, verfahren, ziel):
                worte[position] = f"{worte.get(position, '')} {text}".strip()
    return worte


def vorschlagen(
    konten: list[Konto], rahmen: str, tax: Taxonomie, rechtsform: str, verfahren: str, laenge: int = 4
) -> int:
    """Konten ohne Zuordnung einen Vorschlag geben. Liefert die Zahl der Vorschläge."""
    form = form_von(tax, rechtsform)
    if not form or rahmen not in RAHMEN:
        return 0
    ziele = {id(k): _ziel(rahmen, k.nummer, laenge) for k in konten}
    # Umsatz- und Vorsteuer: Erst der gemeinsame Saldo zeigt, ob es Forderung oder Schuld ist.
    ust = sum(k.saldo for k in konten if ziele[id(k)] == "@ust")
    # Skonti, Nebenkosten und Bestandsveränderungen ohne eigenen Bezug folgen dem Einkauf, den es wirklich gibt.
    waren = "32 33 34 35 36" if rahmen == "SKR03" else "52 53 54 55 56"
    kauf = [k for k in konten if k.saldo > 0]
    nur_material = any(ziele[id(k)].startswith("rawMatConsSup.") for k in kauf) and not any(
        k.nummer.zfill(laenge)[:2] in waren.split() for k in kauf
    )
    anzahl = 0
    for k in konten:
        ziel = ziele[id(k)]
        # Bei der Umsatzsteuer kann sich mit einer neuen Liste die Bilanzseite aller Konten ändern.
        if (k.position and not (ziel == "@ust" and k.automatisch)) or not ziel or not k.saldo:
            continue
        vorher = k.position
        if ziel == "@ust":
            ziel = "receiv.other.vat" if ust > 0 else "liab.other.theroffTax"
        if nur_material and ziel.startswith("purchased."):
            ziel = ziel.replace("purchased.", "rawMatConsSup.")
        if ziel.startswith("@kapital:"):
            _, bewegung, art = ziel.split(":")
            # Eine erstattete Privatsteuer steht im Haben eines Entnahmekontos und ist eine Einlage, umgekehrt ebenso.
            if bewegung in ("entnahme", "einlage"):
                bewegung = "entnahme" if k.saldo > 0 else "einlage"
            if form == "EU":
                k.position = f"{PRIVAT}.{BEWEGUNGEN[bewegung][1]}"
            elif form == "PG":
                k.position, k.bewegung, k.kapitalart = KAPITALKONTO, bewegung, art
        else:
            soll, _, haben = (t.strip() for t in ziel.partition("|"))
            k.position = aufloesen(tax, form, verfahren, haben if haben and k.saldo < 0 else soll)
        if k.position and k.position != vorher:
            k.vorschlag = k.automatisch = True
            anzahl += 1
    return anzahl
